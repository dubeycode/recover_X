"""Allocation map: which byte ranges of a source are allocated, free, metadata...

A file explorer only sees what the directory ("register") lists. Recovery needs
the opposite view: the storage regions that are *not* allocated to any current
file, because that is where deleted content can survive until it is reused.

Region kinds
------------
- ``allocated``    clusters/blocks that belong to a current file or directory
- ``unallocated``  free clusters/blocks: deleted content may remain here
- ``metadata``     boot sectors, FATs, bitmaps, inode tables, superblocks
- ``unknown``      no allocation information (unrecognised or unsupported
                   filesystem, gaps between partitions): carving is possible,
                   but results may be files that still exist
- ``unreadable``   a partition extends past the end of the image (truncated)

Content classes (zero-filled, erased 0xFF, high-entropy) are measured by
``RegionStats`` while Deep Scan reads the regions it carves.
"""

from __future__ import annotations

import bisect
import re
import zlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import Enum


class RegionKind(str, Enum):
    ALLOCATED = "allocated"
    UNALLOCATED = "unallocated"
    METADATA = "metadata"
    UNKNOWN = "unknown"
    UNREADABLE = "unreadable"

    @property
    def label(self) -> str:
        return {
            "allocated": "Allocated (current files)",
            "unallocated": "Unallocated (free space)",
            "metadata": "Filesystem metadata",
            "unknown": "No allocation information",
            "unreadable": "Unreadable (beyond end of image)",
        }[self.value]


@dataclass(frozen=True)
class Region:
    start: int
    length: int
    kind: RegionKind
    note: str = ""

    @property
    def end(self) -> int:
        return self.start + self.length


class AllocationMap:
    """Non-overlapping, sorted regions covering ``[0, size)`` of a source (plus unreadable tails)."""

    def __init__(self, regions: Iterable[Region]) -> None:
        merged: list[Region] = []
        for r in sorted((r for r in regions if r.length > 0), key=lambda r: r.start):
            if merged and merged[-1].kind is r.kind and merged[-1].end == r.start and merged[-1].note == r.note:
                last = merged.pop()
                r = Region(last.start, last.length + r.length, r.kind, r.note)
            merged.append(r)
        self.regions = merged
        self._starts = [r.start for r in merged]

    def kind_at(self, offset: int) -> RegionKind:
        i = bisect.bisect_right(self._starts, offset) - 1
        if i >= 0 and offset < self.regions[i].end:
            return self.regions[i].kind
        return RegionKind.UNKNOWN

    def ranges(self, *kinds: RegionKind) -> list[tuple[int, int]]:
        return [(r.start, r.length) for r in self.regions if r.kind in kinds]

    def totals(self) -> dict[str, int]:
        out = {k.value: 0 for k in RegionKind}
        for r in self.regions:
            out[r.kind.value] += r.length
        return out


Run = tuple[int, int, bool]  # first unit index, number of units, allocated?

_STATE_RUN = re.compile(rb"\x00+|[^\x00]+")
#: the eight allocation bits of a bitmap byte (least significant first) as eight bytes of 0 or 1
_BITS = [bytes(b >> i & 1 for i in range(8)) for b in range(256)]
_BITMAP_CHUNK = 64 * 1024


def unit_runs(chunks: Iterable[bytes]) -> Iterator[Run]:
    """Collapse allocation states (one byte per cluster/block, 0 = free) into ``(first_index, count, allocated)`` runs.

    The states arrive in chunks; a run that crosses a chunk boundary is reported once.
    """
    start = count = 0
    current: bool | None = None
    for chunk in chunks:
        for m in _STATE_RUN.finditer(chunk):
            n = m.end() - m.start()
            allocated = chunk[m.start()] != 0
            if allocated is current:
                count += n
                continue
            if current is not None:
                yield start, count, current
            start, count, current = start + count, n, allocated
    if current is not None:
        yield start, count, current


def bitmap_runs(bitmap: bytes | bytearray, count: int) -> Iterator[Run]:
    """Runs of the first ``count`` bits of an allocation bitmap (1 = allocated).

    Units the bitmap does not cover have an unknown state and are treated as allocated, so nothing there is presented
    as free space.
    """
    covered = min(count, len(bitmap) * 8)

    def chunks() -> Iterator[bytes]:
        for pos in range(0, ceil_div(covered, 8), _BITMAP_CHUNK):
            states = b"".join(map(_BITS.__getitem__, bitmap[pos : pos + _BITMAP_CHUNK]))
            yield states[: covered - pos * 8]

    yield from _with_tail(unit_runs(chunks()), covered, count)


def table_runs(chunks: Iterable[bytes], covered: int, count: int) -> Iterator[Run]:
    """Runs of ``count`` units of which only the first ``covered`` have a state in ``chunks``; the rest is allocated."""
    yield from _with_tail(unit_runs(chunks), covered, count)


def _with_tail(runs: Iterable[Run], covered: int, count: int) -> Iterator[Run]:
    last: Run | None = None
    for run in runs:
        if last is not None:
            yield last
        last = run
    if count > covered:
        if last is not None and last[2]:
            last = (last[0], last[1] + count - covered, True)
        else:
            if last is not None:
                yield last
            last = (covered, count - covered, True)
    if last is not None:
        yield last


def ceil_div(a: int, b: int) -> int:
    return -(-a // b)


def regions_from_units(data_start: int, unit_size: int, runs: Iterable[Run], *, note: str = "") -> list[Region]:
    """Turn allocation runs (unit index 0 starts at ``data_start``) into byte regions."""
    out = []
    for idx, count, allocated in runs:
        out.append(Region(data_start + idx * unit_size, count * unit_size,
                          RegionKind.ALLOCATED if allocated else RegionKind.UNALLOCATED, note))
    return out


def clip_to_source(regions: list[Region], source_size: int) -> list[Region]:
    """Split regions at the source end; the part beyond becomes ``unreadable``."""
    out: list[Region] = []
    for r in regions:
        if r.end <= source_size:
            out.append(r)
        elif r.start >= source_size:
            out.append(Region(r.start, r.length, RegionKind.UNREADABLE, "beyond the end of the image"))
        else:
            out.append(Region(r.start, source_size - r.start, r.kind, r.note))
            out.append(Region(source_size, r.end - source_size, RegionKind.UNREADABLE, "beyond the end of the image"))
    return out


# --------------------------------------------------------------- content classes
STAT_BLOCK = 64 * 1024
ENTROPY_PROBE = 4096


@dataclass
class RegionStats:
    """Content classes of the bytes Deep Scan read, in 64 KiB blocks.

    ``high_entropy`` is estimated from how well the first 4 KiB of each block
    compresses: encrypted (and already compressed) data does not compress.
    """

    bytes_total: int = 0
    zero: int = 0
    erased_ff: int = 0
    high_entropy: int = 0
    data: int = 0
    blocks: int = 0

    def feed(self, data: bytes) -> None:
        for i in range(0, len(data), STAT_BLOCK):
            block = data[i : i + STAT_BLOCK]
            n = len(block)
            self.blocks += 1
            self.bytes_total += n
            if block.count(0) == n:
                self.zero += n
            elif block.count(0xFF) == n:
                self.erased_ff += n
            else:
                probe = block[:ENTROPY_PROBE]
                if len(zlib.compress(probe, 1)) >= len(probe) * 0.98:
                    self.high_entropy += n
                else:
                    self.data += n

    def as_dict(self) -> dict[str, int]:
        return {"bytes_read": self.bytes_total, "zero_filled": self.zero, "erased_ff": self.erased_ff,
                "high_entropy": self.high_entropy, "other_data": self.data}
