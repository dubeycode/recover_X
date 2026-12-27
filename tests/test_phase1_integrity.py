"""Honest results: strict checks, damaged metadata, long names, large files."""

from __future__ import annotations

import ctypes
import io
import random
import threading
import time
import tracemalloc
import zipfile

import pytest
from PIL import Image

from conftest import make_jpeg, make_mp4, make_png, make_wav
from recoverx import native
from recoverx.core.errors import InsufficientStorageError, OperationCancelled, PathPolicyError
from recoverx.engines.allocation import bitmap_runs, table_runs
from recoverx.engines.carving.carver import boundary_for
from recoverx.engines.carving.mp4 import scan_mp4
from recoverx.engines.carving.reader import BoundedReader
from recoverx.engines.carving.types import FileType
from recoverx.engines.filesystem.volumes import open_layout
from recoverx.engines.recovery.metadata_engine import MetadataRecoveryEngine
from recoverx.engines.recovery.model import AllocationStatus, Completeness, Confidence, RecoveryStatus, assess
from recoverx.sources.base import BytesSource
from recoverx.utils import paths
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.validation import image_validator, jpeg_strict
from recoverx.validation.status import ValidationResult, ValidationStatus
from recoverx.validation.validator import validate_candidate
from tools.rx_images import ExfatImage, Ext4Image, FatImage


def validate(ft: FileType, data: bytes, cancel: CancelToken = NEVER) -> ValidationResult:
    src = BytesSource(data)
    return validate_candidate(ft, src, boundary_for(ft, BoundedReader(src, 0, len(data), NEVER)),
                              max_decode_bytes=64 << 20, cancel=cancel)


# ------------------------------------------------------------------------------ strict JPEG check
VARIANTS = {
    "baseline": {}, "progressive": {"progressive": True}, "optimised": {"optimize": True},
    "444": {"subsampling": 0}, "422": {"subsampling": 1}, "restart": {"restart_marker_blocks": 7},
    "progressive-restart": {"progressive": True, "restart_marker_rows": 1}, "q1": {"quality": 1},
    "q100": {"quality": 100, "subsampling": 0},
}


def picture(mode: str, options: dict, size=(333, 217), seed: int = 4) -> bytes:
    rnd = random.Random(seed)
    noise = Image.frombytes("L", (size[0] // 3 + 1, size[1] // 3 + 1),
                            rnd.randbytes((size[0] // 3 + 1) * (size[1] // 3 + 1))).resize(size)
    img = Image.merge("RGB", (noise, Image.linear_gradient("L").resize(size), noise.rotate(180))).convert(mode)
    out = io.BytesIO()
    img.save(out, "JPEG", **{"quality": 85, **options})
    return out.getvalue()


@pytest.mark.parametrize(("name", "mode"), [
    (name, mode) for name, options in VARIANTS.items() for mode in ("RGB", "L", "CMYK")
    if mode != "L" or "subsampling" not in options])  # grey pictures have no colour subsampling
def test_intact_jpeg_variants_pass_the_strict_check(mode, name):
    result = validate(FileType.JPEG, picture(mode, VARIANTS[name]))
    assert result.status is ValidationStatus.VALIDATED and result.no_damage_found, result.detail
    assert not result.verified and "no checksum" in result.unverified  # strong evidence is not proof


@pytest.mark.parametrize("name", VARIANTS)
@pytest.mark.parametrize("fill", ["zeros", "random"])
def test_overwritten_part_of_a_jpeg_is_noticed(name, fill):
    data = bytearray(picture("RGB", VARIANTS[name], size=(640, 480)))
    a, b = int(len(data) * 0.5), int(len(data) * 0.6)
    data[a:b] = bytes(b - a) if fill == "zeros" else random.Random(1).randbytes(b - a)
    result = validate(FileType.JPEG, bytes(data))
    assert not result.no_damage_found and result.status is not ValidationStatus.VALIDATED, result.detail


def test_strict_check_works_in_several_threads_at_once():
    good, bad = make_jpeg(320, 240, seed=1), bytearray(make_jpeg(320, 240, seed=2))
    bad[len(bad) // 2 : len(bad) // 2 + 2000] = bytes(2000)
    wrong = []

    def work(data, expected):
        for _ in range(20):
            if jpeg_strict.check_jpeg(data).intact is not expected:
                wrong.append(expected)

    threads = [threading.Thread(target=work, args=(bytes(d), e)) for d, e in ((good, True), (bad, False)) * 3]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not wrong


def test_without_any_strict_check_completeness_is_unknown(monkeypatch):
    monkeypatch.setattr(image_validator, "check_jpeg", lambda _d: None)
    result = validate(FileType.JPEG, make_jpeg())
    a = assess(validation=result, allocation=AllocationStatus.UNALLOCATED, layout="no_fat_chain", file_type="jpeg",
               end_found=True, content_present=True)
    assert (a.status, a.completeness, a.confidence) == (RecoveryStatus.RECOVERABLE, Completeness.UNKNOWN,
                                                        Confidence.MEDIUM)
    assert "could not be checked" in a.failure_reason


@pytest.mark.parametrize("ft,data,verified", [
    (FileType.PNG, make_png(), True), (FileType.WAV, make_wav(), False), (FileType.MP4, make_mp4(), False),
    (FileType.JPEG, make_jpeg(), False)], ids=["png", "wav", "mp4", "jpeg"])
def test_only_formats_with_a_checksum_are_verified(ft, data, verified):
    result = validate(ft, data)
    assert result.status is ValidationStatus.VALIDATED
    assert result.verified is verified and bool(result.unverified) is not verified


def test_native_loader_refuses_other_interface_versions(monkeypatch, tmp_path):
    class OtherVersion:
        class rx_media_abi:  # noqa: N801 - stands for the exported function
            restype = None

            def __new__(cls):
                return native.MEDIA_ABI + 1

    fake = tmp_path / "rx_media.dll"
    fake.write_bytes(b"x")
    monkeypatch.delenv("RECOVERX_NO_NATIVE", raising=False)
    monkeypatch.setattr(native, "library_path", lambda _n: fake)
    monkeypatch.setattr(ctypes, "CDLL", lambda _p: OtherVersion)
    native._media.cache_clear()
    try:
        assert native.check_jpeg(make_jpeg()) is None and "interface version" in native.media_status()
        monkeypatch.setattr(ctypes, "CDLL", lambda _p: (_ for _ in ()).throw(OSError("blocked")))
        native._media.cache_clear()
        assert native.check_jpeg(make_jpeg()) is None and "blocked" in native.media_status()
    finally:
        native._media.cache_clear()


@pytest.mark.skipif(native.media_status() != "active", reason="native module not built")
@pytest.mark.parametrize("name", VARIANTS)
def test_native_check_agrees_with_libjpeg(name):
    good = picture("RGB", VARIANTS[name], size=(640, 480))
    assert native.check_jpeg(good).intact and jpeg_strict._check_with_qt(good).intact
    for cut in (0.3, 0.5, 0.8):
        bad = bytearray(good)
        at = int(len(bad) * cut)
        bad[at : at + 900] = random.Random(at).randbytes(900)
        assert not native.check_jpeg(bytes(bad)).intact and not jpeg_strict._check_with_qt(bytes(bad)).intact
        bad[at : at + 900] = bytes(900)  # valid codes that can fill the right number of blocks
        assert native.check_jpeg(bytes(bad)).intact <= jpeg_strict._check_with_qt(bytes(bad)).intact
        assert not jpeg_strict.check_jpeg(bytes(bad)).intact


@pytest.mark.parametrize("seed", range(4, 12))
def test_empty_area_that_decodes_cleanly_is_noticed(seed):
    good = picture("RGB", {}, size=(640, 480), seed=seed)
    assert jpeg_strict.check_jpeg(good).intact
    for cut in (0.3, 0.5, 0.8):
        bad = bytearray(good)
        at = int(len(bad) * cut)
        bad[at : at + 900] = bytes(900)
        assert not jpeg_strict.check_jpeg(bytes(bad)).intact


@pytest.mark.parametrize("options", [{}, {"optimize": True}, {"subsampling": 0}, {"quality": 100}, {"quality": 1},
                                     {"progressive": True}], ids=str)
@pytest.mark.parametrize("colour", [0, 128, 255])
@pytest.mark.parametrize("mode", ["L", "RGB"])
def test_plain_pictures_are_not_called_damaged(mode, colour, options):
    if mode == "L":
        options = {k: v for k, v in options.items() if k != "subsampling"}
    img = Image.new("L", (1600, 1200), colour).convert(mode)
    img.paste(Image.linear_gradient("L").convert(mode), (40, 40))  # a detail in a large plain area
    out = io.BytesIO()
    img.save(out, "JPEG", **options)
    assert jpeg_strict.check_jpeg(out.getvalue()).intact


def test_damaged_headers_do_not_break_the_empty_area_check():
    good, rnd = picture("RGB", {}), random.Random(9)
    for _ in range(3000):
        bad = bytearray(good[: rnd.randrange(2, 1500)])
        for _ in range(3):
            bad[rnd.randrange(len(bad))] = rnd.randrange(256)
        jpeg_strict._blank_area(bytes(bad))


# ------------------------------------------------------------------------------ large files
def test_missing_part_of_a_text_file_is_not_called_recoverable():
    text = ValidationResult(ValidationStatus.VALIDATED, "Decodes as UTF-8 text.")
    a = assess(validation=text, allocation=AllocationStatus.UNALLOCATED, layout="contiguous_assumed",
               file_type="text", end_found=True, content_present=True, missing_bytes=4096)
    assert a.status is RecoveryStatus.PARTIALLY_RECOVERABLE and a.completeness is Completeness.PARTIAL


@pytest.fixture(scope="module")
def large_zip() -> bytes:
    out = io.BytesIO()
    block = random.Random(3).randbytes(1 << 20)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        z.writestr("small.txt", "hello")
        with z.open("video.bin", "w") as fh:
            for _ in range(66):
                fh.write(block)
    return out.getvalue()


def test_zip_above_the_memory_limit_is_checked_in_pieces(large_zip):
    tracemalloc.start()
    try:
        result = validate(FileType.ZIP, large_zip)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert result.status is ValidationStatus.VALIDATED and result.verified, result.detail
    assert peak < 32 << 20
    damaged = bytearray(large_zip)
    damaged[len(damaged) // 2] ^= 1
    result = validate(FileType.ZIP, bytes(damaged))
    assert result.status is ValidationStatus.PARTIALLY_VALID and "1 of 2" in result.detail


def test_zip_check_can_be_cancelled(large_zip):
    token = CancelToken()
    token.cancel()
    src = BytesSource(large_zip)
    boundary = boundary_for(FileType.ZIP, BoundedReader(src, 0, len(large_zip), NEVER))
    with pytest.raises(OperationCancelled):
        validate_candidate(FileType.ZIP, src, boundary, max_decode_bytes=64 << 20, cancel=token)


def test_zip_bomb_is_refused_without_being_unpacked():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z, z.open("bomb", "w", force_zip64=True) as fh:
        for _ in range(1100):
            fh.write(bytes(1 << 20))
    t = time.monotonic()
    result = validate(FileType.ZIP, out.getvalue())
    assert result.status is ValidationStatus.NOT_VALIDATED and time.monotonic() - t < 1


def test_video_without_end_and_index_keeps_a_limited_part():
    head = make_mp4(moov_first=False)[:24]
    data = head + (900 << 20).to_bytes(4, "big") + b"mdat" + bytes(3000)
    b = scan_mp4(BoundedReader(BytesSource(data), 0, len(data), NEVER), unindexed_bytes=1000)
    assert not b.end_found and b.length == 1000 and "no index" in b.notes[-1]
    b = scan_mp4(BoundedReader(BytesSource(data), 0, len(data), NEVER))
    assert b.length == len(data)


# ------------------------------------------------------------------------------ allocation in bulk
def slow_runs(states):
    out = []
    for i, s in enumerate(states):
        if out and out[-1][2] == s:
            out[-1] = (out[-1][0], out[-1][1] + 1, s)
        else:
            out.append((i, 1, s))
    return out


def test_bulk_allocation_runs_equal_a_simple_loop():
    rnd = random.Random(1)
    for count in (0, 1, 7, 8, 9, 1000, 600_000):
        bitmap = b"".join(rnd.choice((b"\0" * 40, b"\xff" * 40, rnd.randbytes(3))) for _ in range(count // 100 + 1))
        covered = min(count, len(bitmap) * 8)
        want = [bool(bitmap[i // 8] >> (i % 8) & 1) for i in range(covered)] + [True] * (count - covered)
        assert list(bitmap_runs(bitmap, count)) == slow_runs(want)
    chunks = [b"\0\0\1", b"\1\1", b"", b"\0"]
    assert list(table_runs(chunks, 6, 9)) == [(0, 2, False), (2, 3, True), (5, 1, False), (6, 3, True)]


@pytest.mark.parametrize("image", [FatImage, ExfatImage, Ext4Image])
def test_volume_runs_agree_with_is_allocated(image):
    img = image()
    for i in range(6):
        img.add_file(f"/F{i}.JPG", make_jpeg(seed=i))
    img.delete("/F2.JPG")
    img.delete("/F4.JPG")
    vol = open_layout(BytesSource(img.raw())).volumes[0]
    states = [vol.is_allocated(u) for u in range(vol.first_unit(), vol.unit_count())]
    assert list(vol.allocation_runs()) == slow_runs(states)
    assert vol.free_units() == states.count(False)


# ------------------------------------------------------------------------------ hostile metadata
@pytest.mark.parametrize("image", [FatImage, ExfatImage, Ext4Image])
def test_random_damage_to_metadata_never_breaks_a_scan(image):
    img = image()
    for i in range(5):
        img.add_file(f"/File number {i}.jpg", make_jpeg(seed=i))
        img.delete(f"/File number {i}.jpg")
    img.add_file("/keep.txt", b"hello")
    clean = img.raw()
    end = 2 << 20  # boot sectors, tables, bitmaps and folders are at the start
    used = [i for i in range(0, end, 32) if clean[i : i + 32].strip(b"\0")]
    rnd = random.Random(7)
    slowest = 0.0
    for _ in range(60):
        raw = bytearray(clean)
        for _ in range(rnd.randrange(1, 30)):
            at = rnd.choice(used) + rnd.randrange(32)
            raw[at] = rnd.choice((0, 0xFF, 0x7F, 0x80, rnd.randrange(256)))
        src, found = BytesSource(bytes(raw)), []
        t = time.monotonic()
        layout = open_layout(src)
        MetadataRecoveryEngine().scan(src, layout, found.append)
        layout.allocation_map()
        slowest = max(slowest, time.monotonic() - t)
    assert slowest < 10


# ------------------------------------------------------------------------------ names and paths
@pytest.mark.parametrize("name,limit", [
    ("Holiday " * 20 + "2026.jpg", 120), ("x" * 300 + ".docx", 120), ("😀" * 100 + ".png", 60), ("a" * 50, 20),
    ("name." + "e" * 200, 40)])
def test_shortened_names_fit_and_keep_a_real_extension(name, limit):
    short = paths.shorten(name, limit)
    assert 0 < len(short.encode("utf-16-le")) // 2 <= limit
    assert not short.endswith((" ", "."))
    if len(name.rpartition(".")[2]) <= 10 and "." in name:
        assert short.endswith("." + name.rpartition(".")[2])


def test_long_phone_folders_are_shortened_but_stay_apart(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "_LIMITED", True)
    root = tmp_path / "out"
    deep = ["A very long folder name " + "x" * 60] * 4
    a, b = paths.safe_subdir(root, [*deep, "one"]), paths.safe_subdir(root, [*deep, "two"])
    assert a != b and a.parent == b.parent == root and a.name.startswith("one_")
    assert paths.safe_subdir(root, ["DCIM", "Camera"]) == root / "DCIM" / "Camera"
    a.mkdir(parents=True)
    first, fh = paths.open_new_file(a, "Holiday " * 40 + ".jpg")
    fh.close()
    second, fh = paths.open_new_file(a, "Holiday " * 40 + ".jpg")
    fh.close()
    assert first != second and first.suffix == second.suffix == ".jpg"
    assert max(len(str(first)), len(str(second))) < 260


def test_destination_with_a_too_long_path_is_refused_before_copying(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "_LIMITED", True)
    parent = tmp_path
    while len(str(parent)) < 150:
        parent = parent / "folder"
    parent.mkdir(parents=True)
    with pytest.raises(PathPolicyError, match="too long"):
        paths.create_unique_dir(parent, "RecoverX_export")
    assert not list(parent.iterdir())


def test_export_without_enough_space_is_refused(tmp_path):
    paths.require_space(tmp_path, 1)
    with pytest.raises(InsufficientStorageError, match="Not enough free space"):
        paths.require_space(tmp_path, 1 << 60)
