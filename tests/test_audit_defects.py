"""Regression tests for the defects of the first audit (docs/01-existing-system-audit.md, section 4).

Every test here failed before its fix. The section titles name the defect.
"""

from __future__ import annotations

import io
import random
import struct
import tracemalloc

import pytest
from PIL import Image

from conftest import make_jpeg, make_mp4, make_pdf
from recoverx.core.config import AppConfig
from recoverx.database.repository import Repository
from recoverx.engines.filesystem.volumes import open_layout
from recoverx.engines.recovery.deep_engine import DeepScanEngine
from recoverx.engines.recovery.metadata_engine import MetadataRecoveryEngine
from recoverx.engines.recovery.model import Completeness, RecoveryStatus
from recoverx.services.case_service import CaseService
from recoverx.services.recovery_service import RecoveryService
from recoverx.services.scan_service import ScanService
from recoverx.sources.base import BytesSource
from recoverx.utils.cancel import CancelToken
from recoverx.utils.paths import safe_component
from tools.rx_images import ExfatImage, Ext4Image, FatImage


def quick(raw: bytes) -> list:
    src, out = BytesSource(raw), []
    MetadataRecoveryEngine().scan(src, open_layout(src), out.append)
    return out


def deep(raw: bytes) -> list:
    src, out = BytesSource(raw), []
    DeepScanEngine().scan(src, open_layout(src), out.append)
    return out


def card_with_damaged_file(name: str, data: bytes, fill) -> bytes:
    """A deleted file whose middle clusters were reused by a file that has since been deleted too."""
    img = FatImage()
    clusters = img.add_file(name, data)
    img.delete(name)
    for c in clusters[int(len(clusters) * 0.45) : int(len(clusters) * 0.60)]:
        img.img[img.cluster_off(c) : img.cluster_off(c) + img.cs] = fill(img.cs)
    return img.raw()


def claims_complete(candidates: list) -> list[str]:
    return [c.recovery_id for c in candidates
            if c.recovery_status is RecoveryStatus.RECOVERABLE and c.completeness is Completeness.COMPLETE]


def _noise(n: int) -> bytes:  # no 0xFF, so no JPEG marker appears by accident
    return random.Random(9).randbytes(n).replace(b"\xff", b"\xfe")


# ------------------------------------------------------------------------------ D-01 accuracy of "Recoverable"
@pytest.mark.parametrize("scan", [quick, deep])
@pytest.mark.parametrize("fill", [bytes, _noise], ids=["zeros", "foreign-bytes"])
def test_damaged_jpeg_is_not_called_complete(scan, fill):
    raw = card_with_damaged_file("/A.JPG", make_jpeg(640, 480, seed=3), fill)
    assert not claims_complete(scan(raw))


def test_fragmented_jpeg_with_foreign_data_is_not_called_complete():
    photo, other = make_jpeg(640, 480, seed=3), make_jpeg(640, 480, seed=99)
    img = FatImage()
    n = -(-len(photo) // img.cs)
    half = n // 2
    img.add_file("/A.JPG", photo, clusters=[*range(100, 100 + half), *range(9000, 9000 + n - half)])
    img.add_file("/B.JPG", other, start=100 + half)
    img.delete("/A.JPG")
    # B's first clusters are reused again: its headers are gone and only its scan data follows A's first half.
    header_b = img.files["/B.JPG"].clusters[:3]
    img.delete("/B.JPG")
    for c in header_b:
        img.img[img.cluster_off(c) : img.cluster_off(c) + img.cs] = _noise(img.cs)
    joined = [c for c in deep(img.raw()) if c.byte_offset == img.cluster_off(100)]
    assert joined, "the photo's header is in free space and must be found"
    assert not claims_complete(joined)


@pytest.mark.parametrize("name,data", [("/A.MP4", make_mp4(60_000)), ("/A.PDF", make_pdf("x" * 20_000))],
                         ids=["mp4", "pdf"])
def test_unchecked_content_is_not_called_complete(name, data):
    assert not claims_complete(quick(card_with_damaged_file(name, data, bytes)))


# ------------------------------------------------------------------------------ D-02 hostile / damaged metadata
def _exfat_with_claimed_length(length: int) -> bytes:
    img = ExfatImage()
    img.add_file("/bad.txt", b"hello")
    record = img.files["/bad.txt"]["offs"]
    img.add_file("/good.jpg", make_jpeg())
    img.delete("/bad.txt")
    img.delete("/good.jpg")
    struct.pack_into("<Q", img.img, record[1] + 24, length)
    return img.raw()


def test_one_damaged_exfat_record_does_not_abort_the_scan():
    names = [c.original_name for c in quick(_exfat_with_claimed_length(1 << 63))]
    assert "good.jpg" in names


def test_exfat_memory_is_bounded_by_the_volume():
    src = BytesSource(_exfat_with_claimed_length((1 << 20) * 4096))  # 4 GiB claimed on a 32 MiB volume
    tracemalloc.start()
    try:
        list(open_layout(src).volumes[0].entries())
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 8 << 20


def test_ext4_memory_is_bounded_by_the_volume():
    img = Ext4Image()
    img.add_file("/a.txt", b"hello")
    inode = img._inode_off(img.files["/a.txt"].inode)
    struct.pack_into("<I", img.img, inode + 4, 0xFFFFFFFF)  # size
    struct.pack_into("<I", img.img, inode + 52, 1 << 21)  # first extent's logical block
    src = BytesSource(img.raw())
    tracemalloc.start()
    try:
        list(open_layout(src).volumes[0].entries())
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 8 << 20


# ------------------------------------------------------------------------------ D-03 source identity, D-04/05 sessions
@pytest.fixture
def services(tmp_path):
    cfg = AppConfig(data_dir=tmp_path / "data", allow_same_volume_export=True)
    cfg.ensure_dirs()
    repo = Repository(cfg.db_path)
    case = CaseService(repo, "tester").create_case(
        customer_reference="c", device_reference="", authorized_by="owner", authorization_scope="card",
        owner_authorization_confirmed=True)
    scans = ScanService(repo, cfg)
    return cfg, repo, case, scans, RecoveryService(repo, cfg, scans)


def _photo_card(path, photos: int = 3):
    img = FatImage()
    for i in range(photos):
        img.add_file(f"/P{i}.JPG", make_jpeg(seed=i))
    for i in range(photos):
        img.delete(f"/P{i}.JPG")
    return img.save(path)


def test_changed_image_is_refused_before_scanning(services, tmp_path):
    _cfg, _repo, case, scans, recovery = services
    path = _photo_card(tmp_path / "card.img")
    src = scans.register_image_source(case.id, path)
    raw = bytearray(path.read_bytes())
    raw[-4096:] = b"\x55" * 4096
    path.write_bytes(raw)
    assert recovery.quick_scan(case.id, src.id).status == "failed"


def test_interrupted_scan_is_closed_on_next_start(services, tmp_path):
    cfg, repo, case, scans, recovery = services
    src = scans.register_image_source(case.id, _photo_card(tmp_path / "card.img"))
    scan_id = recovery.quick_scan(case.id, src.id).scan_id
    with repo.transaction() as conn:  # the state a killed process leaves behind
        conn.execute("UPDATE scans SET status='running', completed_at=NULL WHERE id=?", (scan_id,))
    restarted = Repository(cfg.db_path)
    ScanService(restarted, cfg)
    assert restarted.one("SELECT status FROM scans WHERE id=?", (scan_id,))["status"] != "running"


def test_cancelled_scan_keeps_its_statistics(services, tmp_path):
    _cfg, repo, case, scans, recovery = services
    src = scans.register_image_source(case.id, _photo_card(tmp_path / "card.img"))
    token = CancelToken()
    summary = recovery.deep_scan(case.id, src.id, on_candidate=lambda _c: token.cancel(), cancel=token)
    assert (summary.status, summary.candidates) == ("cancelled", 1)
    assert repo.one("SELECT bytes_scanned FROM scans WHERE id=?", (summary.scan_id,))["bytes_scanned"] > 0


# ------------------------------------------------------------------------------ D-06, D-08
def test_long_name_keeps_its_extension():
    assert safe_component("Holiday " * 20 + "2026.jpg").endswith(".jpg")


def test_intact_108_megapixel_photo_is_recoverable():
    buf = io.BytesIO()
    Image.linear_gradient("L").resize((12000, 9000)).save(buf, "JPEG", quality=30)
    img = FatImage()
    img.add_file("/BIG.JPG", buf.getvalue())
    img.delete("/BIG.JPG")
    assert [c.recovery_status for c in quick(img.raw())] == [RecoveryStatus.RECOVERABLE]
