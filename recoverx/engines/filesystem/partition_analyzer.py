"""Identify the partition scheme (MBR / GPT / none) and file-system types.

This only *identifies* layouts from documented on-disk signatures. The records
inside a filesystem are read by the parsers in ``fat``, ``exfat`` and ``ext4``.
Assumes 512-byte logical sectors, which is standard for SD cards and USB media.
"""

from __future__ import annotations

import struct
import uuid
from dataclasses import dataclass, field

from recoverx.sources.base import ByteSource

SECTOR = 512

_MBR_TYPES = {
    0x01: "FAT12", 0x04: "FAT16 (<32M)", 0x06: "FAT16", 0x07: "NTFS/exFAT", 0x0B: "FAT32 (CHS)",
    0x0C: "FAT32 (LBA)", 0x0E: "FAT16 (LBA)", 0x0F: "Extended (LBA)", 0x05: "Extended",
    0x82: "Linux swap", 0x83: "Linux", 0xEE: "GPT protective", 0xEF: "EFI system",
}

_GPT_TYPES = {
    uuid.UUID("EBD0A0A2-B9E5-4433-87C0-68B6B72699C7"): "Microsoft basic data",
    uuid.UUID("C12A7328-F81F-11D2-BA4B-00A0C93EC93B"): "EFI system",
    uuid.UUID("0FC63DAF-8483-4772-8E79-3D69D8477DE4"): "Linux filesystem",
    uuid.UUID("E3C9E316-0B5C-4DB8-817D-F92DF00215AE"): "Microsoft reserved",
}


@dataclass
class PartitionEntry:
    index: int
    type_name: str
    type_code: str
    start_offset: int
    size_bytes: int
    filesystem: str | None
    name: str = ""


@dataclass
class PartitionInfo:
    scheme: str  # "mbr", "gpt", "none" (file system starts at offset 0), "unknown"
    partitions: list[PartitionEntry] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def filesystems(self) -> list[str]:
        return [p.filesystem for p in self.partitions if p.filesystem]


def detect_filesystem(source: ByteSource, offset: int) -> str | None:
    """Identify a file system by its boot-sector / superblock signature."""
    boot = source.read_at(offset, 2048)
    if len(boot) < 512:
        return None
    if boot[3:11] == b"EXFAT   ":
        return "exFAT"
    if boot[3:11] == b"NTFS    ":
        return "NTFS"
    if boot[510:512] == b"\x55\xaa":
        if boot[82:90] == b"FAT32   ":
            return "FAT32"
        if boot[54:62] in (b"FAT16   ", b"FAT12   ", b"FAT     "):
            return boot[54:59].decode("ascii").strip() or "FAT"
    if len(boot) >= 1024 + 60 and boot[1024 + 56 : 1024 + 58] == b"\x53\xef":
        return "ext2/3/4"
    if len(boot) >= 1028 and boot[1024:1028] == b"\x10\x20\xf5\xf2":
        return "F2FS"
    return None


def analyze_partitions(source: ByteSource) -> PartitionInfo:
    if source.size < SECTOR:
        return PartitionInfo("unknown", notes=["Source is smaller than one sector."])
    fs0 = detect_filesystem(source, 0)
    if fs0:
        return PartitionInfo(
            "none",
            [PartitionEntry(0, "whole device", "-", 0, source.size, fs0)],
            notes=["File system starts at offset 0 (no partition table)."],
        )
    mbr = source.read_at(0, SECTOR)
    if mbr[510:512] != b"\x55\xaa":
        return PartitionInfo("unknown", notes=["No MBR/GPT signature and no recognised file system at offset 0."])

    entries: list[PartitionEntry] = []
    protective = False
    for i in range(4):
        e = mbr[446 + i * 16 : 446 + (i + 1) * 16]
        ptype = e[4]
        lba, count = struct.unpack_from("<II", e, 8)
        if ptype == 0 or count == 0:
            continue
        if ptype == 0xEE:
            protective = True
            continue
        start = lba * SECTOR
        size = count * SECTOR
        notes_fs = detect_filesystem(source, start) if start < source.size else None
        entries.append(PartitionEntry(i + 1, _MBR_TYPES.get(ptype, "Unknown"), f"0x{ptype:02X}", start, size, notes_fs))
    if protective:
        return _analyze_gpt(source)
    info = PartitionInfo("mbr", entries)
    for p in entries:
        if p.start_offset + p.size_bytes > source.size:
            info.notes.append(f"Partition {p.index} extends beyond the end of the image (image may be truncated).")
    if not entries:
        info.notes.append("MBR present but contains no partitions.")
    return info


def _analyze_gpt(source: ByteSource) -> PartitionInfo:
    hdr = source.read_at(SECTOR, 92)
    if hdr[:8] != b"EFI PART":
        return PartitionInfo("gpt", notes=["Protective MBR found but GPT header is missing or damaged."])
    entries_lba, num, esize = struct.unpack_from("<QII", hdr, 72)
    if not (128 <= esize <= 1024) or num > 256:
        return PartitionInfo("gpt", notes=["GPT header has implausible entry layout; not parsed."])
    table = source.read_at(entries_lba * SECTOR, num * esize)
    info = PartitionInfo("gpt")
    for i in range(num):
        e = table[i * esize : (i + 1) * esize]
        if len(e) < 128 or e[:16] == b"\x00" * 16:
            continue
        tguid = uuid.UUID(bytes_le=bytes(e[:16]))
        first, last = struct.unpack_from("<QQ", e, 32)
        if last < first:
            continue
        name = e[56:128].decode("utf-16-le", "replace").rstrip("\x00")
        start = first * SECTOR
        info.partitions.append(
            PartitionEntry(i + 1, _GPT_TYPES.get(tguid, "Unknown"), str(tguid), start, (last - first + 1) * SECTOR,
                           detect_filesystem(source, start) if start < source.size else None, name)
        )
    return info
