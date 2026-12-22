"""Open the filesystems found in a source's partition layout.

Every partition (or the whole source, when there is no partition table) is
tried with the parser for the filesystem its boot sector / superblock names.
Partitions without a parser are reported with the reason; their bytes are
still covered by the allocation map as ``unknown`` so Deep Scan can carve them,
with the warning that results there may be files that still exist.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from recoverx.engines.allocation import AllocationMap, Region, RegionKind, clip_to_source
from recoverx.engines.filesystem.common import FsError, Volume
from recoverx.engines.filesystem.exfat import ExfatVolume
from recoverx.engines.filesystem.ext4 import Ext4Volume
from recoverx.engines.filesystem.fat import FatVolume
from recoverx.engines.filesystem.partition_analyzer import PartitionInfo, analyze_partitions
from recoverx.sources.base import ByteSource

PARSERS = {"FAT12": FatVolume, "FAT16": FatVolume, "FAT32": FatVolume, "FAT": FatVolume, "exFAT": ExfatVolume,
           "ext2/3/4": Ext4Volume}
UNSUPPORTED_REASON = {
    "NTFS": "NTFS metadata (MFT) is not parsed yet",
    "F2FS": "F2FS metadata (checkpoint, SIT, NAT) is not parsed yet; on phones F2FS data is normally encrypted too",
    None: "no filesystem recognised",
}


@dataclass
class VolumeSlot:
    index: int
    offset: int
    length: int
    filesystem: str | None
    volume: Volume | None
    reason: str = ""  # why there is no parser / why parsing failed

    @property
    def label(self) -> str:
        fs = self.volume.kind if self.volume else (self.filesystem or "unknown")
        return f"partition {self.index} ({fs} at 0x{self.offset:X})" if self.index else f"whole image ({fs})"


@dataclass
class SourceLayout:
    partitions: PartitionInfo
    slots: list[VolumeSlot] = field(default_factory=list)
    source_size: int = 0

    @property
    def volumes(self) -> list[Volume]:
        return [s.volume for s in self.slots if s.volume is not None]

    def slot_for(self, offset: int) -> VolumeSlot | None:
        for s in self.slots:
            if s.offset <= offset < s.offset + s.length:
                return s
        return None

    def allocation_map(self) -> AllocationMap:
        """Whole-source map: parsed volumes contribute their regions, everything else is ``unknown``."""
        regions: list[Region] = []
        covered: list[tuple[int, int]] = []
        for s in self.slots:
            if s.volume is not None:
                vr = s.volume.regions()
                regions += vr
                covered.append((s.offset, s.offset + max(s.length, s.volume.size)))
            else:
                regions += clip_to_source([Region(s.offset, s.length, RegionKind.UNKNOWN,
                                                  f"{s.label}: {s.reason}")], self.source_size)
                covered.append((s.offset, s.offset + s.length))
        pos = 0
        for start, end in sorted(covered):
            if start > pos:
                regions.append(Region(pos, start - pos, RegionKind.UNKNOWN, "outside any partition"))
            pos = max(pos, end)
        if pos < self.source_size:
            regions.append(Region(pos, self.source_size - pos, RegionKind.UNKNOWN, "outside any partition"))
        return AllocationMap(_trim_overlaps(regions))


def _trim_overlaps(regions: list[Region]) -> list[Region]:
    out: list[Region] = []
    pos = 0
    for r in sorted(regions, key=lambda r: (r.start, r.kind is RegionKind.UNKNOWN)):
        start = max(r.start, pos)
        if start >= r.end:
            continue
        out.append(Region(start, r.end - start, r.kind, r.note))
        pos = r.end
    return out


def open_layout(source: ByteSource) -> SourceLayout:
    info = analyze_partitions(source)
    layout = SourceLayout(info, source_size=source.size)
    for p in info.partitions:
        if p.filesystem is None and p.type_name.startswith("Extended"):
            continue
        parser = PARSERS.get(p.filesystem or "")
        slot = VolumeSlot(p.index, p.start_offset, p.size_bytes, p.filesystem, None)
        if parser is None:
            slot.reason = UNSUPPORTED_REASON.get(p.filesystem, f"{p.filesystem} is not supported")
        else:
            try:
                slot.volume = parser(source, p.start_offset)
            except (FsError, ValueError, IndexError, struct.error) as exc:  # struct errors on damaged metadata
                slot.reason = f"{p.filesystem} metadata could not be parsed: {exc}"
        layout.slots.append(slot)
    return layout
