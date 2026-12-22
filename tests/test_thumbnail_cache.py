"""Photo previews from thumbnail caches, with a fake adb that behaves like a phone."""

from __future__ import annotations

import csv
import hashlib
from collections.abc import Sequence
from pathlib import Path

import pytest
from conftest import make_jpeg, make_png

from recoverx.adb.adb_client import AdbClient, AdbResult
from recoverx.adb.thumbnail_cache import (
    CACHE_SEARCH_COMMAND, CacheKind, ThumbnailCacheScanner, classify_cache, parse_cache_listing,
)
from recoverx.core.config import AppConfig
from recoverx.core.errors import AdbError, AuthorizationError, PathPolicyError
from recoverx.database.repository import Repository
from recoverx.services.android_service import AndroidService
from recoverx.services.case_service import CaseService
from recoverx.services.export_service import ExportService

DEVICES = "List of devices attached\nSER1  device product:X675 model:Infinix_X675 transport_id:1\n"

T1, T2, T3 = make_jpeg(160, 120, seed=11), make_jpeg(120, 160, seed=12), make_jpeg(200, 150, seed=13)
# Android 9 and older: one file holding many thumbnails back to back, with padding and a damaged entry between them.
THUMBDATA = b"\x00" * 300 + T1 + b"\x00" * 77 + T2 + b"\xff\xd8\xff\xe0garbage" + b"\x00" * 50 + T3 + b"\x00" * 64

PHONE = {
    "/sdcard/DCIM/.thumbnails/.thumbdata4--1967290299": THUMBDATA,
    "/sdcard/DCIM/.thumbnails/1234.jpg": make_jpeg(96, 96, seed=21),
    "/sdcard/Pictures/.thumbnails/77.jpg": T1,  # the same preview as in the thumbnail database
    "/sdcard/Android/media/com.gallery/.imagecache/a8f3e1": make_png(128, 96, color=(200, 40, 40)),
    "/sdcard/Android/media/com.gallery/.imagecache/icon": make_png(16, 16),  # app icon, not a photo
    "/sdcard/DCIM/.thumbnails/.nomedia": b"",
    "/sdcard/Documents/thumbs up.txt": b"not a cache",  # matches the broad search, is not in a hidden folder
    "/sdcard/DCIM/Camera/IMG_1.jpg": b"current photo",
}


def listing(files: dict[str, bytes]) -> str:
    return "".join(f"{len(b)}|1794909598|{p}\n" for p, b in files.items()) + "__RECOVERX_CACHE_SEARCH_DONE__\n"


class FakePhone:
    def __init__(self, files: dict[str, bytes] | None = None, *, search_output: str | None = None) -> None:
        self.files = dict(PHONE if files is None else files)
        self.search_output = search_output
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str], timeout: float) -> AdbResult:
        args = list(args)
        self.calls.append(args)
        if args[:1] == ["devices"]:
            return AdbResult(0, DEVICES, "")
        cmd = args[2:] if args[0] == "-s" else args
        if cmd[:1] == ["shell"] and cmd[1] == CACHE_SEARCH_COMMAND:
            return AdbResult(1, self.search_output if self.search_output is not None else listing(self.files), "")
        if cmd[:2] == ["pull", "-a"]:
            remote, local = cmd[2], Path(cmd[3])
            if remote not in self.files:
                return AdbResult(1, "", f"adb: error: failed to stat remote object '{remote}'")
            local.write_bytes(self.files[remote])
            return AdbResult(0, "1 file pulled", "")
        if cmd[:1] == ["shell"]:
            return AdbResult(0, "", "")
        return AdbResult(1, "", "unknown")


def scanner(phone: FakePhone) -> ThumbnailCacheScanner:
    return ThumbnailCacheScanner(AdbClient(runner=phone))


def test_classify_cache_kinds_and_refusals():
    assert classify_cache("/sdcard/DCIM/.thumbnails/.thumbdata3--1967290299", 9, 1).kind is CacheKind.THUMBDATA
    assert classify_cache("/sdcard/Pictures/.thumbnails/5.jpg", 9, 1).kind is CacheKind.THUMBNAILS
    assert classify_cache("/storage/emulated/0/.thumbcache/x", 9, 1).kind is CacheKind.THUMBNAILS
    assert classify_cache("/sdcard/Android/media/com.x/.cache/img", 9, 1).kind is CacheKind.APP_CACHE
    for path in ("/sdcard/Documents/thumbs up.txt", "/sdcard/Music/cache/song.mp3",
                 "/sdcard/Android/data/com.x/.cache/a.jpg", "/sdcard/Android/obb/.thumbnails/a",
                 "/data/data/com.x/cache/.thumbnails/a", "/sdcard/DCIM/.thumbnails/.nomedia",
                 "/sdcard/DCIM/.thumbnails/.trashed-1-a.jpg", "/sdcard/.thumbnails/../../data/x"):
        assert classify_cache(path, 9, 1) is None, path
    assert classify_cache("/sdcard/DCIM/.thumbnails/empty.jpg", 0, 1) is None  # empty files hold no previews


def test_parse_listing_orders_databases_first_and_ignores_noise():
    files = parse_cache_listing("junk\n1|x|/sdcard/a\n" + listing(PHONE) + listing(PHONE))
    assert [f.kind for f in files] == [CacheKind.THUMBDATA, CacheKind.THUMBNAILS, CacheKind.THUMBNAILS,
                                       CacheKind.APP_CACHE, CacheKind.APP_CACHE]
    assert files[0].folder == "DCIM/.thumbnails"


def test_search_command_is_fixed_and_prunes_app_private_areas():
    phone = FakePhone()
    assert len(scanner(phone).scan("SER1")) == 5
    shell = [c for c in phone.calls if "shell" in c][0]
    assert shell == ["-s", "SER1", "shell", CACHE_SEARCH_COMMAND]
    assert "-path /sdcard/Android/data -o -path /sdcard/Android/obb \\) -prune" in CACHE_SEARCH_COMMAND
    with pytest.raises(AdbError, match="did not finish"):
        scanner(FakePhone(search_output="")).scan("SER1")


def test_extract_previews_from_thumbnail_database_and_caches(tmp_path):
    phone = FakePhone()
    files = scanner(phone).scan("SER1")
    r = scanner(phone).extract("SER1", files, tmp_path, "case1_previews")

    # every cache file is copied byte-for-byte and hashed
    assert len(r.copied) == 5
    for c in r.copied:
        assert c.local_path.read_bytes() == PHONE[c.cache.remote_path]
        assert c.sha256 == hashlib.sha256(PHONE[c.cache.remote_path]).hexdigest()
        assert r.destination / "cache_files" in c.local_path.parents

    # 3 from the database + 1 thumbnail + 1 app cache image; T1 again in Pictures is a duplicate; the icon is skipped
    got = {p.local_path.read_bytes() for p in r.previews}
    assert got == {T1, T2, T3, PHONE["/sdcard/DCIM/.thumbnails/1234.jpg"],
                   PHONE["/sdcard/Android/media/com.gallery/.imagecache/a8f3e1"]}
    assert (r.duplicates, r.too_small) == (1, 1)
    db = [p for p in r.previews if p.cache.kind is CacheKind.THUMBDATA]
    assert [p.offset for p in db] == [THUMBDATA.index(T1), THUMBDATA.index(T2), THUMBDATA.index(T3)]
    assert {(p.width, p.height) for p in db} == {(160, 120), (120, 160), (200, 150)}
    assert all(r.previews_dir in p.local_path.parents for p in r.previews)
    assert r.errors == []

    # the phone was only read: one search, then pulls
    assert all(c[2] in ("shell", "pull") for c in phone.calls if c[:1] == ["-s"])


def test_extract_never_overwrites_and_rejects_bad_input(tmp_path):
    phone = FakePhone()
    files = scanner(phone).scan("SER1")
    r1 = scanner(phone).extract("SER1", files[:1], tmp_path, "same")
    r2 = scanner(phone).extract("SER1", files[:1], tmp_path, "same")
    assert r1.destination != r2.destination
    with pytest.raises(PathPolicyError):
        scanner(phone).extract("SER1", [], tmp_path, "x")
    with pytest.raises(PathPolicyError):
        scanner(phone).extract("SER1", files[:1], tmp_path / "missing", "x")


def test_service_requires_authorized_case_and_records_manifest(data_dir, tmp_path):
    config = AppConfig.load()
    repo = Repository(config.db_path)
    cases = CaseService(repo, config.operator_name)
    exports = ExportService(repo, config)
    svc = AndroidService(repo, config, exports, client=AdbClient(runner=FakePhone()))
    closed = cases.create_case(customer_reference="X", device_reference="phone", authorized_by="Owner",
                               authorization_scope="photos", owner_authorization_confirmed=True)
    cases.close_case(closed.id)
    with pytest.raises(AuthorizationError):
        svc.scan_thumbnail_caches(closed.id, "SER1")
    with pytest.raises(AuthorizationError):
        svc.extract_previews(closed.id, "SER1", [], tmp_path, closed.case_number)

    case = cases.create_case(customer_reference="Y", device_reference="phone", authorized_by="Owner",
                             authorization_scope="photos", owner_authorization_confirmed=True)
    files = svc.scan_thumbnail_caches(case.id, "SER1")
    r = svc.extract_previews(case.id, "SER1", files, tmp_path, case.case_number)
    with open(r.destination / "manifest.csv", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == len(r.previews) == 5
    assert {row["phone_cache_file"] for row in rows} >= {"/sdcard/DCIM/.thumbnails/.thumbdata4--1967290299"}
    kinds = [e["export_kind"] for e in repo.query("SELECT export_kind FROM exports WHERE case_id=?", (case.id,))]
    assert kinds.count("adb_pull") == 5 and kinds.count("carved") == 5
    copies = exports.phone_copies(case.id)
    assert copies[0]["kind"] == "previews" and copies[0]["files"] == 5
    actions = [a["action"] for a in repo.query("SELECT action FROM audit_logs WHERE case_id=?", (case.id,))]
    assert "adb_cache_files_scanned" in actions and "adb_cache_previews_extracted" in actions
