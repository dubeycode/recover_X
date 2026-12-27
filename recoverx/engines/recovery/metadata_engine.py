"""Filesystem Metadata Recovery Engine (Quick Scan).

Reads the filesystem's own records - FAT directory entries, exFAT entry sets,
ext inodes and directory slack - and turns each *deleted* file record into a
recovery candidate. It never lists folders through the operating system and
never reports a current file.

For every deleted record:

1. Take the content address the metadata still gives (first cluster, chain,
   extents). If there is none, the result is "Metadata found".
2. Check each cluster/block against the filesystem's allocation structure. If
   all of them are now allocated, another file overwrote the content
   ("Unrecoverable"); if some are, the result is at best partial.
3. Read the bytes, hash them, and validate the content by its own structure.
4. FAT only: if the contiguous assumption runs into clusters that belong to
   current files, retry with those clusters skipped; on FAT32, if the first
   cluster's high word was cleared (Windows does this), search the
   possible high words for the one where the file's header actually is.
5. FAT and exFAT photos that still do not hold together: search the free clusters
   for the missing pieces (``photo_rebuild``). The recorded size must match.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from recoverx.engines.carving.carver import CarveSettings, sniff_type
from recoverx.engines.carving.types import FileType
from recoverx.engines.filesystem.common import (
    RECORD_ERRORS, FsEntry, Volume, ceil_div, extents_from_units, read_entries,
)
from recoverx.engines.filesystem.exfat import ExfatVolume
from recoverx.engines.filesystem.ext4 import Ext4Volume
from recoverx.engines.filesystem.fat import FatVolume
from recoverx.engines.filesystem.volumes import SourceLayout
from recoverx.engines.recovery.content import ContentCheck, check_content
from recoverx.engines.recovery.model import (
    AllocationStatus, RecoveryCandidate, RecoveryMethod, RecoveryStatus, assess,
)
from recoverx.engines.recovery.photo_rebuild import LAYOUT, PhotoRebuilder, layout_note
from recoverx.sources.base import ByteSource, ExtentSource
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.utils.paths import safe_component
from recoverx.validation.status import ValidationStatus

log = logging.getLogger(__name__)

PREVIEW_TYPES = {"jpeg", "png"}


@dataclass
class MetadataScanStats:
    volumes: list[dict[str, object]] = field(default_factory=list)
    live_files: int = 0
    deleted_records: int = 0
    deleted_folders: int = 0
    candidates: int = 0
    by_status: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    photos_rebuilt: int = 0


def _method(volume: Volume) -> RecoveryMethod:
    if isinstance(volume, ExfatVolume):
        return RecoveryMethod.EXFAT_DELETED_ENTRY
    if isinstance(volume, Ext4Volume):
        return RecoveryMethod.EXT_DELETED_INODE
    return RecoveryMethod.FAT_DELETED_ENTRY


def allocation_of(entry: FsEntry) -> AllocationStatus:
    if not entry.extents:
        return AllocationStatus.NOT_APPLICABLE
    if entry.units_allocated_now == 0:
        return AllocationStatus.UNALLOCATED
    if entry.units_allocated_now >= entry.units_total:
        return AllocationStatus.REUSED
    return AllocationStatus.PARTIALLY_REUSED


class MetadataRecoveryEngine:
    def __init__(self, settings: CarveSettings | None = None) -> None:
        self.settings = settings or CarveSettings()
        self._rebuilder: PhotoRebuilder | None = None

    def scan(self, source: ByteSource, layout: SourceLayout, on_candidate: Callable[[RecoveryCandidate], None], *,
             source_label: str = "source", id_prefix: str = "REC-", cancel: CancelToken = NEVER,
             progress: Callable[[str], None] | None = None,
             stats: MetadataScanStats | None = None) -> MetadataScanStats:
        """Read all deleted records. ``stats`` is filled while the scan runs, also when it is cancelled."""
        stats = stats if stats is not None else MetadataScanStats()
        photos = self._rebuilder = PhotoRebuilder(
            source, cancel, say=(lambda: progress("Looking for the pieces of a split photo")) if progress else None)
        for slot in layout.slots:
            if slot.volume is None:
                stats.notes.append(f"{slot.label}: no metadata recovery - {slot.reason}")
                continue
            vol = slot.volume
            stats.volumes.append({"label": slot.label, **vol.describe()})
            if progress:
                progress(f"Reading {vol.kind} metadata of {slot.label}")
            for entry in read_entries(vol, vol.notes.append):
                cancel.raise_if_cancelled()
                if not entry.deleted:
                    if not entry.is_dir:
                        stats.live_files += 1
                    continue
                if entry.is_dir:
                    stats.deleted_folders += 1
                    continue
                stats.deleted_records += 1
                try:
                    cand = self._candidate(source, vol, entry, f"{source_label} · {slot.label}",
                                           f"{id_prefix}{stats.candidates + 1:05d}", cancel)
                except RECORD_ERRORS as exc:
                    vol.note_bad_record(f"deleted record at 0x{entry.record_offset:X}", exc)
                    continue
                stats.photos_rebuilt = photos.stats.rebuilt
                stats.candidates += 1
                stats.by_status[cand.recovery_status.value] = stats.by_status.get(cand.recovery_status.value, 0) + 1
                on_candidate(cand)
            stats.notes += [f"{slot.label}: {n}" for n in vol.notes]
        stats.notes += photos.stats.notes()
        return stats

    # ------------------------------------------------------------------ helpers
    def _check(self, source: ByteSource, extents: list[tuple[int, int]], ext: str,
               cancel: CancelToken) -> ContentCheck:
        return check_content(ExtentSource(source, extents), extension_hint=ext, settings=self.settings, cancel=cancel)

    def _fat_alternatives(self, source: ByteSource, vol: FatVolume, entry: FsEntry,
                          cancel: CancelToken) -> tuple[FsEntry, ContentCheck | None, str]:
        """Try FAT-specific repairs; returns (entry with chosen layout, its check or None, note)."""
        needed = ceil_div(entry.size, vol.cluster_size)
        hinted = FileType.from_extension(entry.extension)
        first = int(entry.details.get("first_cluster", 0))
        note = ""
        # 1. FAT32 high word cleared on deletion: find the high word where the expected header is.
        if entry.details.get("cluster_high_word_zero") and hinted is not None:
            head = source.read_at(vol.unit_offset(first), 16) if 2 <= first <= vol.max_cluster else b""
            if sniff_type(head.ljust(16, b"\0")) is not hinted:
                matches = []
                for hi in range(1, (vol.max_cluster >> 16) + 1):
                    c = hi << 16 | (first & 0xFFFF)
                    if c > vol.max_cluster or vol.is_allocated(c):
                        continue
                    if sniff_type(source.read_at(vol.unit_offset(c), 16).ljust(16, b"\0")) is hinted:
                        matches.append(c)
                if len(matches) == 1:
                    first = matches[0]
                    note = (f"first-cluster high word was cleared on deletion; restored to cluster {first} where the "
                            f"{hinted.label} header is")
                    clusters = list(range(first, min(first + needed - 1, vol.max_cluster) + 1))
                    entry = _with_layout(entry, vol, clusters, "contiguous_assumed" if needed > 1 else "single_unit",
                                         note)
                elif len(matches) > 1:
                    note = f"first-cluster high word cleared; {len(matches)} possible locations - not guessed"
        # 2. Contiguous run hits clusters of current files: skip them (file may have been written around them).
        if 0 < entry.units_allocated_now < entry.units_total and entry.layout == "contiguous_assumed":
            primary = self._check(source, entry.extents, entry.extension, cancel)
            if primary.validation.status is ValidationStatus.VALIDATED:
                return entry, primary, note
            free: list[int] = []
            c = first
            while len(free) < needed and c <= vol.max_cluster:
                if not vol.is_allocated(c):
                    free.append(c)
                c += 1
            if len(free) == needed:
                alt = _with_layout(entry, vol, free, "contiguous_assumed",
                                   "chain cleared; free clusters after the first one assumed, skipping clusters of "
                                   "current files")
                alt_check = self._check(source, alt.extents, alt.extension, cancel)
                if alt_check.validation.status is ValidationStatus.VALIDATED:
                    return alt, alt_check, note
            return entry, primary, note
        return entry, None, note

    def _rebuilt(self, source: ByteSource, vol: Volume, entry: FsEntry,
                 cancel: CancelToken) -> tuple[FsEntry, ContentCheck, bool] | None:
        """The entry with the layout found by searching the pieces of a split photo, when that gives a sound photo; and
        whether its length is exactly the recorded one and the search for a better combination was finished."""
        assert self._rebuilder is not None
        found = self._rebuilder.rebuild(vol, entry.extents[0][0], entry.size)
        if found is None:
            return None
        pieces = found.pieces[:]
        pieces[-1] = (pieces[-1][0], pieces[-1][1] + entry.size - found.length)  # bytes after the picture, same cluster
        check = self._check(source, pieces, entry.extension, cancel)
        if check.validation.status is not ValidationStatus.VALIDATED:
            return None
        self._rebuilder.stats.rebuilt += 1
        units = sum(ceil_div(n, vol.unit_size) for _offset, n in pieces)
        return replace(entry, extents=pieces, layout=LAYOUT, units_total=units, units_allocated_now=0,
                       layout_note=layout_note(found)), check, not found.message and found.length == entry.size

    def _candidate(self, source: ByteSource, vol: Volume, entry: FsEntry, source_label: str, rid: str,
                   cancel: CancelToken) -> RecoveryCandidate:
        note, settled = "", False
        check: ContentCheck | None = None
        if isinstance(vol, FatVolume) and entry.size:
            entry, check, note = self._fat_alternatives(source, vol, entry, cancel)
        allocation = allocation_of(entry)
        content_present = bool(entry.extents) and allocation is not AllocationStatus.REUSED
        if content_present and check is None:
            check = self._check(source, entry.extents, entry.extension, cancel)
        if (check is not None and self.settings.rebuild_photos and check.file_type == FileType.JPEG.value
                and entry.layout == "contiguous_assumed" and check.validation.status is not ValidationStatus.VALIDATED):
            rebuilt = self._rebuilt(source, vol, entry, cancel)
            if rebuilt is not None:
                entry, check, settled = rebuilt
                allocation = AllocationStatus.UNALLOCATED
        no_content = None
        if not entry.extents:
            no_content = entry.layout_note or "no content address in the metadata"
            if entry.details.get("encrypted"):
                no_content += "; the file was encrypted (fscrypt)"
        elif allocation is AllocationStatus.REUSED:
            no_content = f"all {entry.units_total} cluster(s) now belong to current files: content overwritten"
        a = assess(validation=check.validation if check else None, allocation=allocation, layout=entry.layout,
                   missing_bytes=max(0, entry.size - sum(n for _off, n in entry.extents)),
                   file_type=check.file_type if check else "unknown", end_found=check.end_found if check else False,
                   content_present=content_present, blank=check.blank if check else None, no_content_reason=no_content,
                   size_confirmed=settled)
        if entry.details.get("encrypted") and content_present and a.status is not RecoveryStatus.RECOVERABLE:
            a.failure_reason = "file content is encrypted (fscrypt); it cannot be interpreted without the key"
        ext = (check.extension if check else entry.extension) or "bin"
        ft = check.file_type if check else (FileType.from_extension(entry.extension).value
                                           if FileType.from_extension(entry.extension) else "unknown")
        offset = entry.extents[0][0] if entry.extents else None
        stem = safe_component(entry.name_hint.rsplit(".", 1)[0] if entry.name_reliable else "", fallback="deleted")
        generated = f"{rid}_{stem}.{ext}" if entry.name_reliable else f"{rid}.{ext}"
        meta: dict[str, object] = {
            "filesystem": vol.kind, "name_in_metadata": entry.name_hint, "folder": entry.path,
            "record_offset": entry.record_offset, "layout": entry.layout, "layout_note": entry.layout_note,
            "units_total": entry.units_total, "units_allocated_now": entry.units_allocated_now,
            "times": entry.times, **{k: v for k, v in entry.details.items() if k != "short_name_raw"},
        }
        if note:
            meta["repair"] = note
        if not entry.name_reliable:
            meta["name_note"] = "name only partly known (first character lost on deletion) - not used as file name"
        return RecoveryCandidate(
            recovery_id=rid, generated_name=generated,
            original_name=entry.name_hint if entry.name_reliable else None,
            original_path=entry.full_path if entry.name_reliable else None,
            file_type=ft, extension=ext, estimated_size=entry.size, storage_source=source_label,
            byte_offset=offset, extents=entry.extents if content_present else [],
            recovery_method=_method(vol), allocation_status=allocation,
            validation_status=check.validation.status if check else None,
            validation_detail=check.validation.summary() if check else (no_content or ""),
            confidence=a.confidence, completeness=a.completeness, recovery_status=a.status,
            preview_available=bool(check and content_present and ft in PREVIEW_TYPES
                                   and check.validation.status in (ValidationStatus.VALIDATED,
                                                                   ValidationStatus.PARTIALLY_VALID)),
            failure_reason=a.failure_reason, sha256=check.sha256 if check and content_present else None,
            end_found=bool(check and check.end_found), metadata=meta)


def _with_layout(entry: FsEntry, vol: Volume, clusters: list[int], layout: str, note: str) -> FsEntry:
    return replace(entry, extents=extents_from_units(vol, clusters, entry.size), layout=layout, layout_note=note,
                   units_total=len(clusters), units_allocated_now=sum(1 for c in clusters if vol.is_allocated(c)),
                   details={**entry.details, "clusters": f"{clusters[0]}-{clusters[-1]}" if clusters else ""})
