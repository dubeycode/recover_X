"""Unallocated Space Recovery Engine (Deep Scan) - drives the File Carving Engine.

Deep Scan does not need a single file name. It builds the allocation map of the
whole source (``SourceLayout.allocation_map``) and carves only:

- **unallocated** regions of parsed filesystems (free clusters/blocks, volume
  slack) - where deleted content survives until it is reused; and
- optionally **unknown** regions (unsupported filesystems, space outside
  partitions) - reported as ``carved_unmapped`` with the warning that a result
  there may be a file that still exists.

Allocated clusters and filesystem metadata are never carved, so current files
are not presented as recovered ones. While reading, the engine measures how
much of the scanned space is zero-filled, erased (0xFF), high-entropy
(encrypted or compressed) or other data.

When a carved file starts exactly where a deleted directory entry / inode
points and the sizes agree, the record's name is attached (only when that name
is proven); otherwise the file gets a generated name.

A photo that does not hold together where it was found may be stored in pieces:
the free clusters around it are searched for them (``photo_rebuild``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field

from recoverx.engines.allocation import RegionKind, RegionStats
from recoverx.engines.carving.carver import (
    CarvedCandidate, CarvePosition, CarveProgress, CarveSettings, CarveStats, SignatureCarver,
)
from recoverx.engines.carving.types import FileType
from recoverx.engines.filesystem.common import FsEntry, ceil_div, read_entries
from recoverx.engines.filesystem.volumes import SourceLayout
from recoverx.engines.recovery.content import ContentCheck, check_content
from recoverx.engines.recovery.jpeg_rebuild import RebuildResult
from recoverx.engines.recovery.model import (
    AllocationStatus, RecoveryCandidate, RecoveryMethod, assess,
)
from recoverx.engines.recovery.photo_rebuild import LAYOUT, PhotoRebuilder, layout_note
from recoverx.sources.base import ByteSource, ExtentSource
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.validation.status import ValidationStatus

PREVIEW_TYPES = {"jpeg", "png"}


@dataclass
class DeepScanStats:
    allocation_totals: dict[str, int] = field(default_factory=dict)
    scanned_regions: dict[str, dict[str, int]] = field(default_factory=dict)
    bytes_scanned: int = 0
    signature_hits: int = 0
    rejected_signatures: int = 0
    embedded_skipped: int = 0
    candidates: int = 0
    named_from_metadata: int = 0
    photos_rebuilt: int = 0
    by_status: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


class DeepScanEngine:
    def __init__(self, settings: CarveSettings | None = None) -> None:
        self.settings = settings or CarveSettings()

    def scan(self, source: ByteSource, layout: SourceLayout, on_candidate: Callable[[RecoveryCandidate], None], *,
             include_unmapped: bool = True, source_label: str = "source", id_prefix: str = "REC-",
             progress: Callable[[CarveProgress], None] | None = None, cancel: CancelToken = NEVER,
             stats: DeepScanStats | None = None, on_checkpoint: Callable[[dict[str, object]], None] | None = None,
             resume: dict | None = None, known_hashes: dict[str, int] | None = None) -> DeepScanStats:
        """Search the source. ``stats`` is filled while the scan runs, also when it is cancelled.

        ``on_checkpoint`` receives a JSON-compatible state after every chunk. Pass it back as ``resume``, with the
        hashes of the results stored so far (hash -> index), to continue; the results are the same as without a break.
        """
        amap = layout.allocation_map()
        stats = stats if stats is not None else DeepScanStats()
        stats.allocation_totals = amap.totals()
        kinds = [RegionKind.UNALLOCATED] + ([RegionKind.UNKNOWN] if include_unmapped else [])
        regions = amap.ranges(*kinds)
        if not layout.volumes:
            stats.notes.append("No supported filesystem: the whole source has no allocation map; carved files may be "
                               "files that still exist.")
        elif include_unmapped and amap.totals()[RegionKind.UNKNOWN.value]:
            stats.notes.append("Space without allocation information was carved too; results there are marked "
                               "'no allocation map' and may be existing files.")
        for slot in layout.slots:
            if slot.volume is None:
                stats.notes.append(f"{slot.label}: {slot.reason}")
        if amap.totals()[RegionKind.UNREADABLE.value]:
            stats.notes.append("Part of a partition lies beyond the end of the image (truncated image): not readable.")

        deleted_by_offset = self._deleted_records(layout)
        region_stats = {RegionKind.UNALLOCATED: RegionStats(), RegionKind.UNKNOWN: RegionStats()}
        cstats, position = CarveStats(), CarvePosition()
        if resume:
            cstats, position = CarveStats(**resume["carve"]), CarvePosition(**resume["position"])
            for k, v in resume["regions"].items():
                region_stats[RegionKind(k)] = RegionStats(**v)
            stats.candidates, stats.named_from_metadata = cstats.candidates, int(resume["named"])
            stats.by_status = dict(resume["by_status"])
            stats.photos_rebuilt = int(resume["photos_rebuilt"])
        total = sum(n for _start, n in regions)

        def say() -> None:
            if progress:
                progress(CarveProgress(cstats.bytes_scanned, total, stats.candidates, 0,
                                       "Looking for the pieces of a split photo"))

        photos = PhotoRebuilder(source, cancel, say=say)

        def copy_stats() -> None:
            stats.bytes_scanned = cstats.bytes_scanned
            stats.signature_hits = cstats.signature_hits
            stats.rejected_signatures = cstats.rejected_signatures
            stats.embedded_skipped = cstats.embedded_skipped
            stats.scanned_regions = {k.value: v.as_dict() for k, v in region_stats.items() if v.bytes_total}

        def checkpoint() -> None:
            if on_checkpoint:
                on_checkpoint({"carve": asdict(cstats), "position": asdict(position),
                               "regions": {k.value: asdict(v) for k, v in region_stats.items()},
                               "named": stats.named_from_metadata, "by_status": dict(stats.by_status),
                               "photos_rebuilt": stats.photos_rebuilt})

        def on_chunk(offset: int, data: bytes) -> None:
            kind = amap.kind_at(offset)
            region_stats.get(kind, region_stats[RegionKind.UNKNOWN]).feed(data)

        def deliver(c: CarvedCandidate) -> None:
            stats.candidates += 1
            rid = f"{id_prefix}{stats.candidates:05d}"
            kind, records = amap.kind_at(c.offset), deleted_by_offset.get(c.offset, [])
            record = next((e for e in records if e.units_allocated_now == 0), None)
            rebuilt = self._rebuilt(source, layout, photos, c, kind, record, cancel)
            if rebuilt is not None:
                stats.photos_rebuilt += 1
                # The record's own (contiguous) guess may cross a file lying between the pieces: its size decides.
                length, unit = rebuilt[0].length, layout.slot_for(c.offset).volume.unit_size
                record = next((e for e in records if length <= e.size <= ceil_div(length, unit) * unit), None)
                position.skip_until = max(position.skip_until, c.offset + rebuilt[0].pieces[0][1])  # its own thumbnail
            cand = self._candidate(c, kind, record, rid, layout, source_label, rebuilt)
            if c.duplicate_of_index is not None:
                cand.duplicate_of = f"{id_prefix}{c.duplicate_of_index + 1:05d}"
            if cand.original_name:
                stats.named_from_metadata += 1
            stats.by_status[cand.recovery_status.value] = stats.by_status.get(cand.recovery_status.value, 0) + 1
            on_candidate(cand)

        carver = SignatureCarver(self.settings)
        try:
            carver.carve(source, deliver, progress=progress, cancel=cancel, regions=regions, on_chunk=on_chunk,
                         stats=cstats, position=position, on_checkpoint=checkpoint, known_hashes=known_hashes)
        finally:
            copy_stats()
            stats.notes += photos.stats.notes()
        return stats

    def _rebuilt(self, source: ByteSource, layout: SourceLayout, photos: PhotoRebuilder, c: CarvedCandidate,
                 kind: RegionKind, record: FsEntry | None,
                 cancel: CancelToken) -> tuple[RebuildResult, ContentCheck] | None:
        """Pieces and content of a split photo, when the search gives a sound one."""
        slot = layout.slot_for(c.offset)
        if (not self.settings.rebuild_photos or c.file_type is not FileType.JPEG or kind is not RegionKind.UNALLOCATED
                or c.validation.status is ValidationStatus.VALIDATED or slot is None or slot.volume is None):
            return None
        found = photos.rebuild(slot.volume, c.offset, record.size if record is not None else 0)
        if found is None:
            return None
        check = check_content(ExtentSource(source, found.pieces), extension_hint="jpg", settings=self.settings,
                              cancel=cancel)
        if check.validation.status is not ValidationStatus.VALIDATED:
            return None
        photos.stats.rebuilt += 1
        return found, check

    @staticmethod
    def _deleted_records(layout: SourceLayout) -> dict[int, list[FsEntry]]:
        out: dict[int, list[FsEntry]] = {}
        for vol in layout.volumes:
            for e in read_entries(vol, vol.notes.append):
                if e.deleted and not e.is_dir and e.extents:
                    out.setdefault(e.extents[0][0], []).append(e)
        return out

    def _candidate(self, c: CarvedCandidate, kind: RegionKind, record: FsEntry | None, rid: str,
                   layout: SourceLayout, source_label: str,
                   rebuilt: tuple[RebuildResult, ContentCheck] | None = None) -> RecoveryCandidate:
        extents, length, validation = [(c.offset, c.length)], c.length, c.validation
        digest, end_found, layout_kind = c.sha256, c.boundary.end_found, "contiguous_assumed"
        allocation = AllocationStatus.UNALLOCATED if kind is RegionKind.UNALLOCATED else AllocationStatus.UNKNOWN
        method = (RecoveryMethod.CARVED_UNALLOCATED if allocation is AllocationStatus.UNALLOCATED
                  else RecoveryMethod.CARVED_UNMAPPED)
        meta: dict[str, object] = {"boundary_notes": c.boundary.notes,
                                   **{k: v for k, v in c.boundary.extra.items() if k != "ext"}}
        if rebuilt is not None:
            found, check = rebuilt
            extents, length, validation = found.pieces, found.length, check.validation
            digest, end_found, layout_kind = check.sha256, check.end_found, LAYOUT
            meta = {"layout": LAYOUT, "layout_note": layout_note(found)}
        slot = layout.slot_for(c.offset)
        if slot is not None and slot.volume is not None:
            meta["filesystem"] = slot.volume.kind
            unit = slot.volume.unit_of(c.offset)
            if unit is not None:
                meta["cluster_or_block"] = unit
                meta["unit_aligned"] = slot.volume.unit_offset(unit) == c.offset
        name = path = None
        if record is not None and (record.size == length or (end_found and length <= record.size)):
            meta["matching_deleted_record"] = {"name_in_metadata": record.name_hint, "folder": record.path,
                                               "size_in_metadata": record.size, "times": record.times}
            if record.name_reliable:
                name, path = record.name_hint, record.full_path
        a = assess(validation=validation, allocation=allocation,
                   layout=layout_kind, file_type=c.file_type.value, end_found=end_found,
                   content_present=True,
                   size_confirmed=rebuilt is not None and record is not None and record.size == length
                   and not rebuilt[0].message)
        label = slot.label if slot is not None else "outside partitions"
        return RecoveryCandidate(
            recovery_id=rid, generated_name=f"{rid}_{c.offset:012X}.{c.extension}", original_name=name,
            original_path=path, file_type=c.file_type.value, extension=c.extension, estimated_size=length,
            storage_source=f"{source_label} · {label}", byte_offset=c.offset, extents=extents,
            recovery_method=method, allocation_status=allocation, validation_status=validation.status,
            validation_detail=validation.summary(), confidence=a.confidence, completeness=a.completeness,
            recovery_status=a.status,
            preview_available=c.file_type.value in PREVIEW_TYPES and validation.status in (
                ValidationStatus.VALIDATED, ValidationStatus.PARTIALLY_VALID),
            failure_reason=a.failure_reason, sha256=digest, end_found=end_found, metadata=meta)
