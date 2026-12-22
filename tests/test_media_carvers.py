"""ZIP/Office, MP4/MOV and WAV carving: boundaries, validation, and the cases where a signature is not enough."""

from __future__ import annotations

import struct

import pytest

from recoverx.engines.carving.carver import CarveSettings, SignatureCarver, sniff_type
from recoverx.engines.carving.types import FileType
from recoverx.sources.base import BytesSource
from recoverx.validation.status import ValidationStatus as V


def carve(blob: bytes, **settings):
    out = []
    stats = SignatureCarver(CarveSettings(chunk_size=64 * 1024, **settings)).carve(BytesSource(blob), out.append)
    return out, stats


@pytest.mark.parametrize("kind,ext", [("zip", "zip"), ("docx", "docx"), ("mp4", "mp4"), ("wav", "wav")])
def test_complete_files_are_carved_exactly_and_validated(make, kind, ext):
    data = make[kind]()
    found, _ = carve(make["noise"](7000, 1) + data + make["noise"](9000, 2))
    assert len(found) == 1
    c = found[0]
    assert (c.offset, c.length, c.extension) == (7000, len(data), ext)
    assert c.validation.status is V.VALIDATED and c.boundary.end_found


def test_mov_and_moov_after_mdat(make):
    for data, ext in ((make["mp4"](brand=b"qt  "), "mov"), (make["mp4"](moov_first=False), "mp4")):
        (c,), _ = carve(b"\x00" * 512 + data + b"\x00" * 512)
        assert c.extension == ext and c.validation.status is V.VALIDATED and c.length == len(data)


def test_truncated_files_are_incomplete_not_validated(make):
    for kind in ("zip", "mp4", "wav"):
        data = make[kind]()
        (c,), _ = carve(data[: len(data) * 2 // 3])
        assert c.validation.status in (V.INCOMPLETE, V.CORRUPTED), kind
        assert not c.boundary.end_found


def test_zip_member_crc_damage_is_detected(make):
    data = bytearray(make["zip"](compress=False))
    i = data.find(b"RecoverX test archive")
    data[i] ^= 0xFF  # flip one byte of member data: structure intact, CRC wrong
    (c,), _ = carve(bytes(data))
    assert c.boundary.end_found and c.validation.status in (V.PARTIALLY_VALID, V.CORRUPTED)
    assert "damaged" in c.validation.detail


def test_mp4_without_moov_is_not_called_playable(make):
    data = make["mp4"]()
    moov = data.find(b"moov") - 4
    size = struct.unpack(">I", data[moov : moov + 4])[0]
    no_moov = data[:moov] + struct.pack(">I", size) + b"free" + data[moov + 8 :]
    (c,), _ = carve(no_moov + b"\x00" * 64)
    assert c.validation.status is V.CORRUPTED and "moov" in c.validation.detail


def test_mp4_chunk_offsets_outside_media_are_rejected(make):
    data = bytearray(make["mp4"]())
    i = data.find(b"stco") + 12  # first chunk offset
    struct.pack_into(">I", data, i, 10)  # points into ftyp, not mdat
    (c,), _ = carve(bytes(data) + b"\x00" * 64)
    assert c.validation.status is V.CORRUPTED


def test_wav_with_implausible_format_is_corrupted(make):
    data = bytearray(make["wav"]())
    struct.pack_into("<H", data, 22, 0)  # zero channels
    (c,), _ = carve(bytes(data))
    assert c.validation.status is V.CORRUPTED


def test_bare_signatures_are_rejected_not_reported(make):
    blob = (b"PK\x03\x04\x14\x00" + make["noise"](200, 3) + b"\x00\x00\x00\x18ftypisom" + make["noise"](200, 4)
            + b"RIFF\x00\x00\x00\x00WAVE" + make["noise"](200, 5))
    found, stats = carve(blob)
    assert found == [] and stats.rejected_signatures == 3


def test_heic_is_not_mistaken_for_video():
    assert sniff_type(b"\x00\x00\x00\x18ftypheic" + bytes(4)) is None
    assert sniff_type(b"\x00\x00\x00\x18ftypisom" + bytes(4)) is FileType.MP4


def test_jpeg_inside_validated_zip_is_not_reported_twice(make):
    data = make["zip"]({"photo.jpg": make["jpeg"]()}, compress=False)
    found, stats = carve(data)
    assert [c.file_type for c in found] == [FileType.ZIP] and stats.embedded_skipped >= 1


def test_regions_restrict_search_and_stop_boundaries(make):
    jpg = make["jpeg"](seed=9)
    blob = b"\x00" * 4096 + jpg + b"\x00" * 4096 + jpg
    out: list = []
    SignatureCarver(CarveSettings(chunk_size=64 * 1024)).carve(
        BytesSource(blob), out.append, regions=[(4096 + len(jpg) + 4096, len(jpg))])
    assert [c.offset for c in out] == [4096 + len(jpg) + 4096]
    # A region that ends inside the file: the candidate stops at the region end and is incomplete.
    out.clear()
    SignatureCarver(CarveSettings(chunk_size=64 * 1024)).carve(BytesSource(blob), out.append,
                                                               regions=[(4096, len(jpg) // 2)])
    assert len(out) == 1 and out[0].length == len(jpg) // 2 and out[0].validation.status is V.INCOMPLETE
