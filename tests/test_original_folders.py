"""Saving found files in the folders they had on the card (``export_findings(original_folders=True)``)."""

from __future__ import annotations

import csv
import hashlib
import struct
from pathlib import Path

import pytest

from recoverx.core.config import AppConfig
from recoverx.database.repository import Repository
from recoverx.services.case_service import CaseService
from recoverx.services.export_service import UNKNOWN_FOLDER, ExportService, original_folder
from recoverx.services.recovery_service import RecoveryService
from recoverx.services.scan_service import ScanService
from recoverx.utils.paths import make_subdir
from tools.rx_images import ExfatImage, Ext4Image, FatImage


class Shop:
    """Registers an image, scans it and saves everything that was found."""

    def __init__(self, folder: Path, out: Path) -> None:
        cfg = AppConfig.load()
        cfg.allow_same_volume_export = True  # the test folders share one drive
        self.folder, self.out = folder, out
        self.repo = Repository(cfg.db_path)
        self.scans = ScanService(self.repo, cfg)
        self.recovery = RecoveryService(self.repo, cfg, self.scans)
        self.exports = ExportService(self.repo, cfg)
        self.case = CaseService(self.repo, "t").create_case(
            customer_reference="C", device_reference="card", authorized_by="O", authorization_scope="s",
            owner_authorization_confirmed=True).id

    def scan(self, raw: bytes, kind: str = "quick", name: str = "card.img") -> list[dict]:
        path = self.folder / name
        path.write_bytes(raw)
        source = self.scans.register_image_source(self.case, path).id
        scan = getattr(self.recovery, f"{kind}_scan")(self.case, source)
        return [dict(r) for r in self.recovery.candidates(scan.scan_id)]

    def save(self, rows: list[dict], **options) -> tuple[dict[str, str], list[dict]]:
        """({relative path: SHA-256}, manifest rows); every selected file must have been saved."""
        s = self.exports.export_findings(self.case, [r["id"] for r in rows], self.out,
                                         **{"original_folders": True, **options})
        assert not s.failed and s.exported == len(rows)
        files = {p.relative_to(s.destination).as_posix(): sha(p.read_bytes())
                 for p in s.destination.rglob("*") if p.is_file() and p != s.manifest}
        with open(s.manifest, encoding="utf-8", newline="") as fh:
            manifest = list(csv.DictReader(fh))
        assert {m["file"].replace("\\", "/"): m["sha256"] for m in manifest} == files
        return files, manifest


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def shop(data_dir, tmp_path, out) -> Shop:
    return Shop(tmp_path, out)


def small_fat() -> FatImage:
    return FatImage(size=8 << 20, cluster_size=512, fat_bits=16)


def fill(img, files: dict[str, bytes]) -> None:
    """Create the files with their folders, then delete the files."""
    for path, data in files.items():
        parts = path.split("/")[1:-1]
        for i in range(1, len(parts) + 1):
            folder = "/" + "/".join(parts[:i])
            if folder not in img.dirs if hasattr(img, "dirs") else folder not in img.files:
                img.mkdir(folder)
        img.add_file(path, data)
    for path in files:
        img.delete(path)


@pytest.mark.parametrize("kind", ["quick", "deep"])
@pytest.mark.parametrize("image", [FatImage, small_fat, ExfatImage], ids=["fat32", "fat16", "exfat"])
def test_files_return_to_their_folders(shop, make, image, kind):
    files = {"/top level.png": make["png"](text="0"),
             "/DCIM/100CANON/first photo.png": make["png"](text="1"),
             "/DCIM/101CANON/first photo.png": make["png"](text="2"),  # equal name, other folder
             "/Urlaub Österreich/Tag 1/see.photo.png": make["png"](text="3")}
    img = image()
    fill(img, files)
    rows = shop.scan(img.raw(), kind)
    saved, manifest = shop.save(rows)
    assert saved == {"recoverable" + path: sha(data) for path, data in files.items()}
    assert {m["original_folder"] for m in manifest} == {"/", "/DCIM/100CANON", "/DCIM/101CANON",
                                                        "/Urlaub Österreich/Tag 1"}


def test_without_the_option_nothing_changes(shop, make):
    img = small_fat()
    fill(img, {"/DCIM/one photo.png": make["png"]()})
    saved, manifest = shop.save(shop.scan(img.raw()), original_folders=False)
    assert list(saved) == ["recoverable/one photo.png"]
    assert manifest[0]["original_folder"] == "/DCIM"  # still written down


def test_folder_is_used_when_only_the_file_name_is_lost(shop, make):
    img = small_fat()
    fill(img, {"/DCIM/IMG_0001.PNG": make["png"]()})  # short name: its first character is gone
    (row,) = shop.scan(img.raw())
    assert row["original_name"] is None and row["original_path"] is None
    saved, _ = shop.save([row])
    assert list(saved) == [f"recoverable/DCIM/{row['filename']}"]


def test_deleted_folder_is_restored_too(shop, make):
    data = make["png"]()
    img = small_fat()
    fill(img, {"/Summer holiday/lake view.png": data})
    img.delete("/Summer holiday")
    saved, _ = shop.save(shop.scan(img.raw()))
    assert saved == {"recoverable/Summer holiday/lake view.png": sha(data)}


@pytest.mark.parametrize("known", [True, False])
def test_ext_folder_is_never_invented(shop, make, known):
    """Without its directory entry a deleted inode says nothing about its folder; it must not appear at the top level."""
    img = Ext4Image()
    img.mkdir("/Pictures")
    img.add_file("/Pictures/stays.png", make["png"](text="a"))
    img.add_file("/Pictures/lost.png", make["png"](text="b"))
    img.delete("/Pictures/lost.png", keep_extents=True)
    raw = img.raw()
    if not known:
        assert raw.count(b"lost.png") == 1
        at = raw.index(b"lost.png")
        raw = raw[: at - 8] + bytes(16) + raw[at + 8 :]
    (row,) = shop.scan(raw)
    saved, manifest = shop.save([row])
    if known:
        assert list(saved) == ["recoverable/Pictures/lost.png"]
    else:
        assert original_folder(row) is None and manifest[0]["original_folder"] == ""
        assert list(saved) == [f"recoverable/{UNKNOWN_FOLDER}/{row['filename']}"]


def test_carved_file_without_a_record_goes_to_the_unknown_folder(shop, make):
    img = small_fat()
    img.mkdir("/DCIM")
    img.add_file("/DCIM/gone for good.png", make["png"]())
    img.delete("/DCIM/gone for good.png", style="wipe_entry")
    (row,) = shop.scan(img.raw(), "deep")
    saved, _ = shop.save([row])
    assert list(saved) == [f"recoverable/{UNKNOWN_FOLDER}/{row['filename']}"]


def test_damaged_files_stay_apart_from_good_ones(shop, make):
    good, bad = make["png"](text="good"), bytearray(make["png"](200, 200, text="bad"))
    bad[len(bad) // 2] ^= 0xFF
    img = small_fat()
    fill(img, {"/DCIM/good one.png": good, "/DCIM/bad one.png": bytes(bad)})
    saved, _ = shop.save(shop.scan(img.raw()))
    assert set(saved) == {"recoverable/DCIM/good one.png", "partially_recoverable/DCIM/bad one.png"}


def two_partitions(first: bytes, second: bytes) -> bytes:
    start1, start2 = 2048, 2048 + len(first) // 512
    mbr = bytearray(512)
    for i, (start, data) in enumerate(((start1, first), (start2, second))):
        mbr[446 + 16 * i : 462 + 16 * i] = struct.pack("<B3sB3sII", 0, b"\x00\x02\x00", 0x06, b"\xfe\xff\xff", start,
                                                      len(data) // 512)
    mbr[510:512] = b"\x55\xaa"
    return bytes(mbr) + bytes(start1 * 512 - 512) + first + second


def test_equal_folders_of_two_partitions_are_not_mixed(shop, make):
    a, b = make["png"](text="a"), make["png"](text="b")
    one, two = small_fat(), small_fat()
    fill(one, {"/DCIM/my photo.png": a})
    fill(two, {"/DCIM/my photo.png": b})
    rows = shop.scan(two_partitions(one.raw(), two.raw()))
    saved, _ = shop.save(rows)
    by_hash = {h: Path(p).parts for p, h in saved.items()}
    assert set(by_hash) == {sha(a), sha(b)}
    for data, number in ((a, 1), (b, 2)):
        status, storage, *rest = by_hash[sha(data)]
        assert status == "recoverable" and rest == ["DCIM", "my photo.png"]
        assert storage.startswith(f"{number} - ") and f"partition {number}" in storage
    saved, _ = shop.save(rows[:1])  # files of one partition need no extra folder
    assert list(saved) == ["recoverable/DCIM/my photo.png"]


@pytest.mark.parametrize("folder_first", [True, False])
def test_file_and_folder_with_the_same_name(shop, make, folder_first):
    """A card can have had a file and, at another time, a folder of the same name. On the PC both must be saved."""
    a, b = make["png"](text="a"), make["png"](text="b")
    img = small_fat()

    def old_file():
        img.add_file("/My Backup", a, start=3000)
        img.delete("/My Backup")

    def old_folder():
        img.mkdir("/My Backup")
        img.add_file("/My Backup/inside it.png", b, start=2000)
        img.delete("/My Backup/inside it.png")
        img.delete("/My Backup")

    for step in (old_folder, old_file) if folder_first else (old_file, old_folder):
        step()
    saved, _ = shop.save(shop.scan(img.raw()))
    file, folder = ("My Backup_1", "My Backup") if folder_first else ("My Backup", "My Backup_1")
    assert saved == {f"recoverable/{file}": sha(a), f"recoverable/{folder}/inside it.png": sha(b)}


def test_folder_names_cannot_leave_the_destination(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    for names in (["..", "..", "x"], ["C:", "Windows"], ["a\\..\\..\\b"], ["CON"], [". ."], ["", "", "ok"]):
        made = make_subdir(root, names)
        assert made.is_dir() and made.resolve().is_relative_to(root.resolve()) and made != root
    assert [p.name for p in tmp_path.iterdir()] == ["r"]


def test_very_deep_folders_are_still_saved(shop, make):
    data = make["png"]()
    folder = "/" + "/".join(f"a rather long folder name {i}" for i in range(12))
    img = small_fat()
    fill(img, {f"{folder}/deep photo.png": data})
    saved, manifest = shop.save(shop.scan(img.raw()))
    assert list(saved.values()) == [sha(data)] and manifest[0]["original_folder"] == folder


@pytest.mark.parametrize("text", [None, "", "{", "{}", '{"folder": 5}', '{"folder": ""}'])
def test_findings_without_usable_folder(text):
    assert original_folder({"metadata_json": text, "original_name": None}) is None
