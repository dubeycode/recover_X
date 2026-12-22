"""Mandatory proof of concept: real deleted-file recovery from a controlled, unencrypted disk image.

Runs the whole product path (case -> registration -> Quick/Deep Scan -> export) on
an image file containing developer-owned test files and proves, step by step:

1. a known test file exists in the image;
2. its directory entry is removed by a controlled deletion;
3. normal file enumeration no longer finds it;
4. its residual content is still in the image;
5. the recovery engine identifies it;
6. it is exported to a separate location;
7. the exported file's SHA-256 equals the original's.

Negative cases: overwritten, corrupted, absent (zeroed) and inaccessible
(beyond a truncated image's end, or encrypted-looking) content must NOT be
reported as recovered. The source image must be byte-identical afterwards.
"""

from __future__ import annotations

import hashlib
import random
from pathlib import Path

import pytest

from recoverx.core.config import AppConfig
from recoverx.core.errors import ExportError
from recoverx.database.repository import Repository
from recoverx.engines.filesystem.volumes import open_layout
from recoverx.engines.recovery.logical import list_existing_files
from recoverx.services.case_service import CaseService
from recoverx.services.export_service import ExportService
from recoverx.services.recovery_service import RecoveryService
from recoverx.services.scan_service import ScanService
from recoverx.sources.disk_image import DiskImageSource
from tools.rx_images import FatImage


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def file_sha(p: Path) -> str:
    return sha(p.read_bytes())


@pytest.fixture
def svc(data_dir: Path):
    cfg = AppConfig.load()
    cfg.operator_name = "poc"
    cfg.allow_same_volume_export = True  # tmp folders share one drive
    cfg.chunk_size = 256 * 1024
    repo = Repository(cfg.db_path)
    cases = CaseService(repo, "poc")
    scans = ScanService(repo, cfg)
    case = cases.create_case(customer_reference="Developer", device_reference="synthetic FAT32 image",
                             authorized_by="Developer (owner of all test files)",
                             authorization_scope="controlled test image", owner_authorization_confirmed=True)
    return {"cfg": cfg, "repo": repo, "case": case.id, "scans": scans, "recovery": RecoveryService(repo, cfg, scans),
            "exports": ExportService(repo, cfg)}


def register(svc, path: Path) -> int:
    return svc["scans"].register_image_source(svc["case"], path).id


def test_proof_of_concept_deleted_jpeg_is_recovered_bit_exact(svc, make, tmp_path):
    original = make["jpeg"](640, 480, seed=2026)
    img = FatImage()
    img.mkdir("/DCIM")
    img.add_file("/DCIM/Family Picnic.jpg", original)
    img.add_file("/DCIM/STAYS.JPG", make["jpeg"](seed=1))
    (tmp_path / "images").mkdir()
    before = img.save(tmp_path / "images" / "before.img", mbr=True)

    # 1. the test file exists and the filesystem lists it with the original content
    with DiskImageSource(before) as src:
        listed = {f.path: f for f in list_existing_files(open_layout(src))}
        assert "/DCIM/Family Picnic.jpg" in listed
        from recoverx.sources.base import ExtentSource
        f = listed["/DCIM/Family Picnic.jpg"]
        assert ExtentSource(src, list(f.extents)).read_at(0, f.size) == original

    # 2. controlled deletion, as Windows does it on FAT32
    img.delete("/DCIM/Family Picnic.jpg", style="windows")
    image = img.save(tmp_path / "images" / "after.img", mbr=True)
    image_hash = file_sha(image)

    # 3. normal enumeration no longer finds it
    with DiskImageSource(image) as src:
        assert [f.path for f in list_existing_files(open_layout(src))] == ["/DCIM/STAYS.JPG"]

    # 4. residual content is still in the image
    assert image.read_bytes().find(original) > 0

    # 5. the engine identifies it - by metadata (Quick Scan) and by content (Deep Scan)
    sid = register(svc, image)
    q = svc["recovery"].quick_scan(svc["case"], sid)
    assert q.status == "completed" and q.candidates == 1
    (row,) = svc["recovery"].candidates(q.scan_id)
    assert row["original_name"] == "Family Picnic.jpg" and row["recovery_status"] == "recoverable"
    assert row["recovery_method"] == "fat_deleted_entry" and row["allocation_status"] == "unallocated"
    assert row["content_hash"] == sha(original)
    d = svc["recovery"].deep_scan(svc["case"], sid)
    deep_rows = svc["recovery"].candidates(d.scan_id)
    assert [r["content_hash"] for r in deep_rows] == [sha(original)]  # STAYS.JPG is allocated: not reported
    assert deep_rows[0]["recovery_method"] == "carved_unallocated"

    # 6. exported to a separate location
    out = tmp_path / "recovered"
    out.mkdir()
    summary = svc["exports"].export_findings(svc["case"], [row["id"], deep_rows[0]["id"]], out)
    assert summary.exported == 2 and not summary.failed
    exported = sorted(p for p in summary.destination.rglob("*.jpg"))
    assert [p.name for p in exported][0] == "Family Picnic.jpg"

    # 7. checksum of every exported file equals the original test file
    assert all(file_sha(p) == sha(original) for p in exported)
    # ...and the source was only read
    assert file_sha(image) == image_hash


def _scan_both(svc, image: Path):
    sid = register(svc, image)
    q = svc["recovery"].candidates(svc["recovery"].quick_scan(svc["case"], sid).scan_id)
    d = svc["recovery"].candidates(svc["recovery"].deep_scan(svc["case"], sid).scan_id)
    return q, d


def _image(tmp_path: Path, make, mutate) -> tuple[Path, bytes]:
    original = make["jpeg"](400, 300, seed=77)
    img = FatImage()
    clusters = img.add_file("/victim photo.jpg", original)
    img.delete("/victim photo.jpg", style="windows")
    mutate(img, clusters)
    (tmp_path / "img").mkdir(exist_ok=True)
    return img.save(tmp_path / "img" / "case.img"), original


def test_negative_overwritten(svc, make, tmp_path):
    image, original = _image(tmp_path, make, lambda img, cl: img.overwrite_clusters(cl, new_name="/NEWFILE.BIN"))
    q, d = _scan_both(svc, image)
    (row,) = q
    assert row["recovery_status"] == "unrecoverable" and row["allocation_status"] == "reused"
    assert row["content_hash"] == "" and d == []
    out = tmp_path / "out"
    out.mkdir()
    s = svc["exports"].export_findings(svc["case"], [row["id"]], out)
    assert s.exported == 0 and "no recoverable content" in s.failed[0]


def test_negative_corrupted(svc, make, tmp_path):
    def corrupt(img, cl):
        mid = img.cluster_off(cl[len(cl) // 2])
        img.img[mid : mid + img.cs * 3] = random.Random(1).randbytes(img.cs * 3)
    image, original = _image(tmp_path, make, corrupt)
    q, d = _scan_both(svc, image)
    for rows in (q, d):
        (row,) = rows
        assert (row["recovery_status"], row["validation_status"]) == ("partially_recoverable", "corrupted")
        assert row["confidence"] == "low" and row["content_hash"] != sha(original)


def test_negative_absent_content(svc, make, tmp_path):
    def wipe(img, cl):
        for c in cl:
            img.img[img.cluster_off(c) : img.cluster_off(c) + img.cs] = bytes(img.cs)  # wiped / TRIMmed
    image, _ = _image(tmp_path, make, wipe)
    q, d = _scan_both(svc, image)
    (row,) = q
    assert row["recovery_status"] == "unrecoverable" and "zero-filled" in row["failure_reason"]
    assert d == []


def test_negative_metadata_and_content_absent(svc, make, tmp_path):
    original = make["jpeg"](seed=78)
    img = FatImage()
    clusters = img.add_file("/gone.jpg", original)
    img.delete("/gone.jpg", style="wipe_entry")
    for c in clusters:
        img.img[img.cluster_off(c) : img.cluster_off(c) + img.cs] = bytes(img.cs)
    (tmp_path / "i").mkdir()
    q, d = _scan_both(svc, img.save(tmp_path / "i" / "x.img"))
    assert q == [] and d == []


def test_negative_inaccessible_truncated_image(svc, make, tmp_path):
    original = make["jpeg"](400, 300, seed=79)
    img = FatImage()
    img.add_file("/late.jpg", original, start=60_000)  # near the end of the volume
    img.delete("/late.jpg", style="linux")
    raw = img.raw(mbr=True)
    cut = raw.find(original) + 2000  # the image ends inside the file
    (tmp_path / "t").mkdir()
    image = tmp_path / "t" / "truncated.img"
    image.write_bytes(raw[:cut])
    q, d = _scan_both(svc, image)
    (row,) = q
    assert row["recovery_status"] == "partially_recoverable" and row["content_hash"] != sha(original)
    assert all(r["recovery_status"] != "recoverable" for r in d)
    report = svc["recovery"].device_analysis(svc["case"], register(svc, image))
    assert report.allocation["unreadable"] > 0


def test_negative_encrypted_looking_content(svc, make, tmp_path):
    def encrypt(img, cl):
        for c in cl:  # what a deleted file-based-encrypted file looks like without its key
            img.img[img.cluster_off(c) : img.cluster_off(c) + img.cs] = random.Random(c).randbytes(img.cs)
    image, original = _image(tmp_path, make, encrypt)
    sid = register(svc, image)
    q = svc["recovery"].candidates(svc["recovery"].quick_scan(svc["case"], sid).scan_id)
    deep = svc["recovery"].deep_scan(svc["case"], sid)
    assert q[0]["recovery_status"] != "recoverable"
    assert svc["recovery"].candidates(deep.scan_id) == []
    assert deep.stats["scanned_regions"]["unallocated"]["high_entropy"] > 0


def test_independent_fat_implementation_cross_check(make, tmp_path):
    """pyfatfs (not written by us) formats, writes and deletes; RecoverX must still find the content.

    pyfatfs removes a deleted file's directory entry completely, so metadata recovery has nothing to read -
    the realistic "register entry gone" case - and Deep Scan must carve the content from the free clusters it
    computed from pyfatfs' FAT.
    """
    pytest.importorskip("pyfatfs")
    from pyfatfs.PyFat import PyFat
    from pyfatfs.PyFatFS import PyFatFS

    from recoverx.engines.recovery.deep_engine import DeepScanEngine
    from recoverx.engines.recovery.metadata_engine import MetadataRecoveryEngine

    image = tmp_path / "pyfatfs.img"
    with open(image, "wb") as fh:
        fh.truncate(48 << 20)
    fat = PyFat()
    fat.mkfs(str(image), PyFat.FAT_TYPE_FAT32, size=48 << 20, label="INDEPEND")
    fat.close()
    jpg, png = make["jpeg"](320, 240, seed=31), make["png"](40, 40, text="still here")
    fs = PyFatFS(str(image))
    fs.makedir("/Photos")
    fs.writebytes("/Photos/deleted one.jpg", jpg)
    fs.writebytes("/Photos/existing.png", png)
    fs.close()
    fs = PyFatFS(str(image))
    fs.remove("/Photos/deleted one.jpg")
    assert fs.listdir("/Photos") == ["existing.png"]  # normal enumeration: gone
    fs.close()
    with DiskImageSource(image) as src:
        layout = open_layout(src)
        assert [f.path for f in list_existing_files(layout)] == ["/Photos/existing.png"]
        quick: list = []
        MetadataRecoveryEngine().scan(src, layout, quick.append)
        assert quick == []  # no deleted record survives in this implementation
        found: list = []
        DeepScanEngine().scan(src, layout, found.append)
    assert [(c.file_type, c.sha256, c.recovery_status.value) for c in found] == [("jpeg", sha(jpg), "recoverable")]
