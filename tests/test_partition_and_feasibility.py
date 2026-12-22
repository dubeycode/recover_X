"""Partition identification and feasibility labelling on synthetic layouts."""

from __future__ import annotations

import struct
import uuid

from recoverx.analysis.feasibility import FeasibilityLabel, assess_disk_image, sample_source
from recoverx.engines.filesystem.partition_analyzer import analyze_partitions
from recoverx.sources.base import BytesSource


def fat32_boot() -> bytes:
    b = bytearray(512)
    b[0:3] = b"\xeb\x58\x90"
    b[3:11] = b"MSDOS5.0"
    b[82:90] = b"FAT32   "
    b[510:512] = b"\x55\xaa"
    return bytes(b)


def exfat_boot() -> bytes:
    b = bytearray(512)
    b[0:3] = b"\xeb\x76\x90"
    b[3:11] = b"EXFAT   "
    b[510:512] = b"\x55\xaa"
    return bytes(b)


def mbr(entries: list[tuple[int, int, int]]) -> bytes:
    b = bytearray(512)
    for i, (ptype, lba, count) in enumerate(entries):
        e = 446 + i * 16
        b[e + 4] = ptype
        struct.pack_into("<II", b, e + 8, lba, count)
    b[510:512] = b"\x55\xaa"
    return bytes(b)


def test_mbr_with_fat32_partition():
    img = bytearray(mbr([(0x0C, 2048, 4096)]) + b"\x00" * (2048 * 512 - 512))
    img += fat32_boot() + b"\x00" * (4095 * 512)
    info = analyze_partitions(BytesSource(bytes(img)))
    assert info.scheme == "mbr"
    assert [(p.type_code, p.start_offset, p.filesystem) for p in info.partitions] == [("0x0C", 2048 * 512, "FAT32")]
    assert info.notes == []


def test_truncated_image_is_noted():
    img = mbr([(0x0C, 1, 100_000)]) + fat32_boot()
    info = analyze_partitions(BytesSource(img))
    assert any("beyond the end" in n for n in info.notes)


def test_superfloppy_exfat():
    info = analyze_partitions(BytesSource(exfat_boot() + b"\x00" * 4096))
    assert info.scheme == "none" and info.filesystems == ["exFAT"]


def test_gpt():
    img = bytearray(mbr([(0xEE, 1, 0xFFFFFFFF)]))
    hdr = bytearray(512)
    hdr[0:8] = b"EFI PART"
    struct.pack_into("<QII", hdr, 72, 2, 4, 128)
    img += hdr
    table = bytearray(4 * 128)
    table[0:16] = uuid.UUID("EBD0A0A2-B9E5-4433-87C0-68B6B72699C7").bytes_le
    struct.pack_into("<QQ", table, 32, 8, 15)
    table[56:56 + 10] = "DATA\x00".encode("utf-16-le")
    img += table + b"\x00" * (8 * 512 - len(img) - len(table))
    img += exfat_boot() + b"\x00" * (7 * 512)
    info = analyze_partitions(BytesSource(bytes(img)))
    assert info.scheme == "gpt"
    p = info.partitions[0]
    assert (p.type_name, p.start_offset, p.size_bytes, p.filesystem, p.name) == (
        "Microsoft basic data", 8 * 512, 8 * 512, "exFAT", "DATA")


def test_unknown_layout():
    assert analyze_partitions(BytesSource(b"\x01" * 4096)).scheme == "unknown"
    assert analyze_partitions(BytesSource(b"")).scheme == "unknown"


def _assess(data: bytes, warning=None):
    src = BytesSource(data)
    return assess_disk_image(src.size, analyze_partitions(src), sample_source(src, block=4096), warning)


def test_feasibility_blank_media_is_low():
    a = _assess(b"\x00" * (1 << 20))
    assert a.label is FeasibilityLabel.LOW
    assert any("blank" in r for r in a.reasons)


def test_feasibility_encrypted_looking_media_is_low(make):
    assert _assess(make["noise"](1 << 20)).label is FeasibilityLabel.LOW


def test_feasibility_container_is_not_accessible():
    a = _assess(b"EVF\x09\x0d\x0a\xff\x00" + b"\x00" * 4096, warning="EnCase E01 evidence container")
    assert a.label is FeasibilityLabel.NOT_ACCESSIBLE


def test_feasibility_filesystem_with_data_is_favorable(make):
    body = b"".join(make["png"](color=(i, i, i)) + b"text " * 200 for i in range(200))
    a = _assess(fat32_boot() + body)
    assert a.label is FeasibilityLabel.FAVORABLE


def test_feasibility_empty_is_insufficient():
    assert _assess(b"").label is FeasibilityLabel.INSUFFICIENT_EVIDENCE


def test_no_percentages_in_feasibility_reasons(make):
    a = _assess(fat32_boot() + make["noise"](100_000))
    assert not any("probab" in r.lower() for r in a.reasons)
