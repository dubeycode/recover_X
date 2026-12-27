"""Streaming signature carver.

Algorithm
---------
1. Read the source in fixed-size chunks (bounded memory) with a small overlap
   so signatures spanning a chunk boundary are still found.
2. Locate all header signatures in the chunk with one compiled regex (C speed).
3. For each hit, walk the format structure forward (``jpeg``/``png``/``pdf``)
   to find the true end, bounded by a per-type maximum size.
4. Reject hits whose following bytes do not follow the format (false positives);
   they are counted, not stored.
5. Validate the candidate, hash it, and detect exact duplicates.
6. Hits that lie *inside* an already validated candidate (e.g. an EXIF
   thumbnail inside a JPEG, an image inside a PDF) are skipped and counted.
   ZIP local headers inside the walked part of *any* ZIP candidate are that
   archive's own members, not new archives, and are skipped too.

Regions
-------
``carve(..., regions=[(start, length), ...])`` restricts the search to those
byte ranges (absolute offsets). Deep Scan passes the *unallocated* ranges of a
parsed filesystem, so files that still exist are not reported as recovered,
and a candidate never runs on into clusters that now belong to another file
(it ends at its region's end and is reported incomplete).

A candidate's bytes are assumed contiguous from the header. Split photos are
put together afterwards by the recovery engines (``recovery/photo_rebuild.py``);
other fragmented files are not.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from recoverx import native
from recoverx.engines.carving.jpeg import SIGNATURE as JPEG_SIG
from recoverx.engines.carving.jpeg import scan_jpeg
from recoverx.engines.carving.mp4 import scan_mp4
from recoverx.engines.carving.pdf import SIGNATURE as PDF_SIG
from recoverx.engines.carving.pdf import scan_pdf
from recoverx.engines.carving.png import SIGNATURE as PNG_SIG
from recoverx.engines.carving.png import scan_png
from recoverx.engines.carving.wav import scan_wav
from recoverx.engines.carving.zip import scan_zip
from recoverx.engines.carving.reader import BoundedReader
from recoverx.engines.carving.types import Boundary, FileType
from recoverx.sources.base import ByteSource, SliceSource
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.validation.duplicate_detector import DuplicateDetector
from recoverx.validation.status import ValidationResult, ValidationStatus
from recoverx.validation.validator import validate_candidate

log = logging.getLogger(__name__)

_MP4_BRANDS = rb"(?:isom|iso[2-9]|mp4[12]|avc1|M4V[ HP]|M4[AB] |qt  |3gp[4-9]|3g2[a-c]|dash|MSNV|f4v |XAVC|mmp4)"
# Header patterns. The JPEG pattern requires a plausible marker byte after FFD8FF.
_PATTERNS: dict[FileType, bytes] = {
    FileType.JPEG: re.escape(JPEG_SIG) + rb"[\xc0-\xfe]",
    FileType.PNG: re.escape(PNG_SIG),
    FileType.PDF: re.escape(PDF_SIG),
    # Local file header with a plausible "version needed" (<= 6.3) byte.
    FileType.ZIP: rb"PK\x03\x04[\x00-\x3f]",
    # ftyp box (size < 256) with a video/audio brand; HEIF/HEIC image brands are deliberately absent.
    FileType.MP4: rb"\x00\x00\x00[\x10-\xff]ftyp" + _MP4_BRANDS,
    FileType.WAV: rb"RIFF.{4}WAVE",
}
# The search pattern for MP4 starts at "ftyp": a pattern whose first byte is 0x00 would make the regex engine try
# every position of zero-filled free space. The 4 size bytes before it are checked in code (_mp4_size_ok).
_SEARCH = {**_PATTERNS, FileType.MP4: rb"ftyp" + _MP4_BRANDS}
_LOOKBEHIND = {FileType.MP4: 4}
_MAX_SIG_LEN = 16
_ALL_TYPES = (FileType.JPEG, FileType.PNG, FileType.PDF, FileType.ZIP, FileType.MP4, FileType.WAV)


@dataclass
class CarveSettings:
    file_types: tuple[FileType, ...] = _ALL_TYPES
    chunk_size: int = 8 * 1024 * 1024
    max_bytes: dict[FileType, int] = field(
        default_factory=lambda: {FileType.JPEG: 64 << 20, FileType.PNG: 64 << 20, FileType.PDF: 256 << 20,
                                 FileType.ZIP: 512 << 20, FileType.MP4: 2048 << 20, FileType.WAV: 1024 << 20}
    )
    pdf_update_lookahead: int = 4 << 20
    max_decode_bytes: int = 64 << 20
    native_search: bool = True  # use the C++ signature search when it is available (same result, faster)
    rebuild_photos: bool = True  # the recovery engines look for the missing pieces of split photos


@dataclass
class CarvedCandidate:
    index: int  # order within this scan
    file_type: FileType
    offset: int
    length: int
    boundary: Boundary
    validation: ValidationResult
    sha256: str
    duplicate_of_index: int | None

    @property
    def extension(self) -> str:
        """Extension refined by the walker (docx, mov...) or the type's default."""
        return str(self.boundary.extra.get("ext") or self.file_type.extension)


@dataclass
class CarveProgress:
    bytes_done: int
    bytes_total: int
    candidates: int
    current_offset: int
    operation: str


@dataclass
class CarveStats:
    bytes_scanned: int = 0
    signature_hits: int = 0
    rejected_signatures: int = 0
    embedded_skipped: int = 0
    candidates: int = 0
    by_status: dict[str, int] = field(default_factory=dict)
    by_type: dict[str, int] = field(default_factory=dict)


@dataclass
class CarvePosition:
    """Where a search stands after a complete chunk; enough to continue it later with the same result."""

    offset: int = -1  # absolute offset of the next chunk; -1 = start
    skip_until: int = -1
    zip_members_until: int = -1


class SignatureCarver:
    def __init__(self, settings: CarveSettings | None = None) -> None:
        self.settings = settings or CarveSettings()
        if not self.settings.file_types:
            raise ValueError("select at least one file type")
        if self.settings.chunk_size < 4096:
            raise ValueError("chunk_size too small")
        # One compiled pattern per type: each keeps the regex engine's literal-prefix fast scan (~2 GB/s). A single
        # alternation of named groups loses it and runs at ~25 MB/s, even over zero-filled space (measured).
        self._regexes = [(ft, re.compile(_SEARCH[ft], re.DOTALL)) for ft in self.settings.file_types]

    def _boundary(self, ft: FileType, source: ByteSource, offset: int, region_end: int, cancel: CancelToken) -> Boundary:
        limit = min(self.settings.max_bytes.get(ft, 64 << 20), region_end - offset)
        reader = BoundedReader(source, offset, limit, cancel)
        return boundary_for(ft, reader, self.settings.pdf_update_lookahead)

    def _native_found(self, data: bytes, want: int) -> list[tuple[int, FileType]] | None:
        """The headers in ``data[:want]`` from the C++ module, in the order the regular expressions would give them
        (type by type), or None when the module cannot answer this block."""
        hits = native.find_signatures(data, want, tuple(ft.value for ft in self.settings.file_types))
        if hits is None:
            return None
        by_type: dict[str, list[tuple[int, FileType]]] = {}
        for offset, name in hits:
            by_type.setdefault(name, []).append((offset, FileType(name)))
        return [hit for ft in self.settings.file_types for hit in by_type.get(ft.value, [])]

    def _hits(self, source: ByteSource, regions: list[tuple[int, int]], cancel: CancelToken,
              progress: Callable[[CarveProgress], None] | None, stats: CarveStats,
              on_chunk: Callable[[int, bytes], None] | None, position: CarvePosition,
              on_checkpoint: Callable[[], None] | None) -> Iterable[tuple[int, FileType, int]]:
        chunk = self.settings.chunk_size
        overlap = _MAX_SIG_LEN - 1
        total = sum(n for _, n in regions)
        done = 0
        for start, length in regions:
            end = start + length
            pos = max(start, position.offset)
            if pos >= end:  # finished before the search was continued
                done += length
                continue
            done += pos - start
            while pos < end:
                cancel.raise_if_cancelled()
                want = min(chunk, end - pos)
                data = source.read_at(pos, min(want + overlap, end - pos))
                if not data:
                    break
                if on_chunk:
                    on_chunk(pos, data[:want])
                found = self._native_found(data, want) if self.settings.native_search else None
                if found is None:
                    found = []
                    for ft, rx in self._regexes:
                        for m in rx.finditer(data):
                            if m.start() >= want:  # belongs to the next chunk (seen again there)
                                break
                            found.append((m.start(), ft))
                found.sort(key=lambda h: h[0] - _LOOKBEHIND.get(h[1], 0))
                for rel, ft in found:
                    back = _LOOKBEHIND.get(ft, 0)
                    hit = pos + rel - back
                    if back:
                        if hit < start or not re.match(_PATTERNS[ft], source.read_at(hit, back + 8), re.DOTALL):
                            continue
                    stats.bytes_scanned = done + rel
                    yield hit, ft, end
                # Every hit of this chunk has been dealt with: a search can be continued from here.
                pos += want
                done += want
                stats.bytes_scanned = done
                position.offset = pos
                if on_checkpoint:
                    on_checkpoint()
                if progress:
                    progress(CarveProgress(done, total, stats.candidates, pos, "Scanning signatures"))

    def carve(
        self,
        source: ByteSource,
        on_candidate: Callable[[CarvedCandidate], None],
        *,
        progress: Callable[[CarveProgress], None] | None = None,
        cancel: CancelToken = NEVER,
        regions: list[tuple[int, int]] | None = None,
        on_chunk: Callable[[int, bytes], None] | None = None,
        stats: CarveStats | None = None,
        position: CarvePosition | None = None,
        on_checkpoint: Callable[[], None] | None = None,
        known_hashes: dict[str, int] | None = None,
    ) -> CarveStats:
        """Carve ``source`` (or only ``regions`` of it). Raises ``OperationCancelled``; candidates already
        delivered via ``on_candidate`` remain valid partial results. ``on_chunk(offset, bytes)`` sees every
        byte scanned exactly once (used for region statistics in the same pass).

        ``stats`` and ``position`` are updated while the search runs, so a caller still has them after a cancellation;
        ``on_checkpoint`` is called whenever they are consistent. To continue a search, pass both back together with
        the hashes of the candidates already found."""
        stats = stats if stats is not None else CarveStats()
        position = position if position is not None else CarvePosition()
        dupes: DuplicateDetector[int] = DuplicateDetector()
        for digest, index in (known_hashes or {}).items():
            dupes.check(digest, index)
        if regions is None:
            regions = [(0, source.size)]
        regions = sorted((max(0, s), min(n, source.size - max(0, s))) for s, n in regions if n > 0 and s < source.size)
        for offset, ft, region_end in self._hits(source, regions, cancel, progress, stats, on_chunk,
                                                  position, on_checkpoint):
            stats.signature_hits += 1
            if offset < position.skip_until or (ft is FileType.ZIP and offset < position.zip_members_until):
                stats.embedded_skipped += 1
                continue
            boundary = self._boundary(ft, source, offset, region_end, cancel)
            if not boundary.plausible:
                stats.rejected_signatures += 1
                continue
            if ft is FileType.ZIP:
                walked = int(boundary.extra.get("walked", boundary.length))
                position.zip_members_until = max(position.zip_members_until, offset + min(walked, boundary.length))
            data = SliceSource(source, offset, boundary.length)
            validation = validate_candidate(ft, data, boundary, max_decode_bytes=self.settings.max_decode_bytes,
                                            cancel=cancel)
            digest = _hash(data, cancel)
            index = stats.candidates
            dup = dupes.check(digest, index)
            cand = CarvedCandidate(index, ft, offset, boundary.length, boundary, validation, digest, dup)
            stats.candidates += 1
            stats.by_status[validation.status.value] = stats.by_status.get(validation.status.value, 0) + 1
            stats.by_type[ft.value] = stats.by_type.get(ft.value, 0) + 1
            if validation.status is ValidationStatus.VALIDATED:
                position.skip_until = max(position.skip_until, offset + boundary.length)
            on_candidate(cand)
            if progress:
                progress(CarveProgress(stats.bytes_scanned, source.size, stats.candidates, offset, f"Validated {ft.value} at 0x{offset:X}"))
        stats.bytes_scanned = sum(n for _, n in regions)
        log.info("carve finished", extra={"fields": {"candidates": stats.candidates, "rejected": stats.rejected_signatures}})
        return stats


def boundary_for(ft: FileType, reader: BoundedReader, pdf_update_lookahead: int = 4 << 20) -> Boundary:
    """Walk the structure of a ``ft`` file starting at the reader's offset 0."""
    if ft is FileType.JPEG:
        return scan_jpeg(reader)
    if ft is FileType.PNG:
        return scan_png(reader)
    if ft is FileType.PDF:
        return scan_pdf(reader, pdf_update_lookahead)
    if ft is FileType.ZIP:
        return scan_zip(reader)
    if ft is FileType.MP4:
        return scan_mp4(reader)
    return scan_wav(reader)


def sniff_type(head: bytes) -> FileType | None:
    """File type whose header pattern matches at offset 0 of ``head`` (>= 16 bytes), if any."""
    for ft in _ALL_TYPES:
        if re.match(_PATTERNS[ft], head, re.DOTALL):
            return ft
    return None


def _hash(data: ByteSource, cancel: CancelToken) -> str:
    h = hashlib.sha256()
    pos = 0
    while pos < data.size:
        cancel.raise_if_cancelled()
        block = data.read_at(pos, 4 << 20)
        if not block:
            break
        h.update(block)
        pos += len(block)
    return h.hexdigest()
