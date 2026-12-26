"""Types shared by the filesystem parsers (FAT, exFAT, ext4).

A parser turns on-disk metadata into ``FsEntry`` records - both current
("live") files and deleted records that are still readable - and builds an
``AllocationMap`` from the filesystem's own allocation structures (FAT,
allocation bitmap, block bitmap). Parsers only read; they never write.
"""

from __future__ import annotations

import struct
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from recoverx.engines.allocation import AllocationMap, Region, Run, ceil_div
from recoverx.sources.base import ByteSource


__all__ = ["RECORD_ERRORS", "FsEntry", "FsError", "Volume", "ceil_div", "extents_from_units", "read_entries"]

#: What damaged or hostile metadata makes a parser raise. One bad record must never end the whole scan.
RECORD_ERRORS = (ValueError, IndexError, KeyError, OverflowError, MemoryError, RecursionError, struct.error)
#: Notes about damaged records kept per volume; the rest is only counted.
MAX_RECORD_NOTES = 20


class FsError(Exception):
    """The structure is not a usable filesystem of this kind (bad boot sector, implausible values)."""


@dataclass
class FsEntry:
    path: str  # folder path inside the volume, e.g. "/DCIM/Camera" (parent folder of the entry)
    name_hint: str  # name as far as metadata shows it; lost characters are "?"
    name_reliable: bool  # True only when the whole name is proven (e.g. long name + matching checksum)
    is_dir: bool
    size: int
    deleted: bool
    #: absolute byte extents of the content, trimmed to ``size``; empty when metadata has no usable address
    extents: list[tuple[int, int]] = field(default_factory=list)
    #: how ``extents`` were derived: "fat_chain", "contiguous_assumed", "no_fat_chain", "extent_tree",
    #: "block_map", "single_unit", "none"
    layout: str = "none"
    layout_note: str = ""
    #: allocation units (clusters/blocks) covered by ``extents``, and how many of them are allocated *now*
    units_total: int = 0
    units_allocated_now: int = 0
    record_offset: int = -1  # absolute offset of the metadata record (directory entry / inode)
    times: dict[str, str] = field(default_factory=dict)
    details: dict[str, object] = field(default_factory=dict)  # first cluster, inode, flags...

    @property
    def full_path(self) -> str:
        return (self.path.rstrip("/") + "/" + self.name_hint) if self.path != "/" else "/" + self.name_hint

    @property
    def extension(self) -> str:
        name = self.name_hint
        return name.rsplit(".", 1)[1].lower() if "." in name.strip(".") else ""


class Volume(ABC):
    """A parsed filesystem inside a source, starting at ``offset``."""

    kind: str = "?"

    def __init__(self, source: ByteSource, offset: int) -> None:
        self.source = source
        self.offset = offset
        self.notes: list[str] = []
        self.bad_records = 0

    def note_bad_record(self, where: str, exc: BaseException) -> None:
        """Remember a record that could not be read; it is skipped, never guessed."""
        self.bad_records += 1
        if self.bad_records <= MAX_RECORD_NOTES:
            self.notes.append(f"damaged record skipped ({where}): {type(exc).__name__} {exc}".rstrip())
        elif self.bad_records == MAX_RECORD_NOTES + 1:
            self.notes.append("more damaged records were skipped; only the first ones are listed")

    @property
    @abstractmethod
    def size(self) -> int: ...

    @property
    @abstractmethod
    def unit_size(self) -> int:
        """Allocation unit (cluster or block) in bytes."""

    @abstractmethod
    def entries(self) -> Iterator[FsEntry]:
        """Every file/folder record found: live ones and readable deleted ones."""

    @abstractmethod
    def regions(self) -> list[Region]:
        """Allocation regions covering the volume (absolute offsets)."""

    @abstractmethod
    def unit_of(self, offset: int) -> int | None:
        """Allocation unit containing absolute ``offset`` (None outside the data area)."""

    @abstractmethod
    def is_allocated(self, unit: int) -> bool: ...

    @abstractmethod
    def unit_offset(self, unit: int) -> int:
        """Absolute byte offset of allocation unit ``unit``."""

    @abstractmethod
    def unit_count(self) -> int:
        """Highest valid unit number + 1."""

    def first_unit(self) -> int:
        return 0

    @abstractmethod
    def allocation_runs(self) -> Iterator[Run]:
        """Allocation state of every unit from ``first_unit()`` on, as runs of equal state."""

    def free_units(self) -> int:
        return sum(count for _first, count, allocated in self.allocation_runs() if not allocated)

    def allocation_map(self) -> AllocationMap:
        return AllocationMap(self.regions())

    def describe(self) -> dict[str, object]:
        return {"filesystem": self.kind, "offset": self.offset, "size": self.size, "unit_size": self.unit_size}


def extents_from_units(volume: Volume, units: list[int], size: int) -> list[tuple[int, int]]:
    """Byte extents for a list of allocation units, coalescing neighbours and trimming to ``size``."""
    out: list[tuple[int, int]] = []
    remaining = size
    us = volume.unit_size
    for u in units:
        if remaining <= 0:
            break
        n = min(us, remaining)
        off = volume.unit_offset(u)
        if out and out[-1][0] + out[-1][1] == off:
            out[-1] = (out[-1][0], out[-1][1] + n)
        else:
            out.append((off, n))
        remaining -= n
    return out


def read_entries(volume: Volume, on_problem: Callable[[str], None]) -> Iterator[FsEntry]:
    """``volume.entries()``, ending with a note instead of an exception when a folder tree is too damaged to walk."""
    try:
        yield from volume.entries()
    except RECORD_ERRORS as exc:
        on_problem(f"reading the metadata stopped early, records may be missing: {type(exc).__name__} {exc}".rstrip())
