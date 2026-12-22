"""Types shared by the filesystem parsers (FAT, exFAT, ext4).

A parser turns on-disk metadata into ``FsEntry`` records - both current
("live") files and deleted records that are still readable - and builds an
``AllocationMap`` from the filesystem's own allocation structures (FAT,
allocation bitmap, block bitmap). Parsers only read; they never write.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field

from recoverx.engines.allocation import AllocationMap, Region
from recoverx.sources.base import ByteSource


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


def ceil_div(a: int, b: int) -> int:
    return -(-a // b)
