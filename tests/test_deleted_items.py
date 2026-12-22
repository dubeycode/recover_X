"""Recently deleted items (Android trash, app recycle bins) with a fake adb that behaves like a real phone."""

from __future__ import annotations

import csv
import hashlib
from collections.abc import Sequence
from pathlib import Path

import pytest

from recoverx.adb.adb_client import AdbClient, AdbResult
from recoverx.adb.deleted_items import (
    SEARCH_COMMAND, DeletedItem, DeletedItemFinder, DeletedSource, classify, parse_listing,
)
from recoverx.core.config import AppConfig
from recoverx.core.errors import AdbError, AuthorizationError, OperationCancelled, PathPolicyError
from recoverx.database.repository import Repository
from recoverx.services.android_service import AndroidService
from recoverx.services.case_service import CaseService
from recoverx.services.export_service import ExportService
from recoverx.ui.pages.android import erase_text
from recoverx.utils.cancel import CancelToken

DEVICES = "List of devices attached\nSER1  device product:X675 model:Infinix_X675 transport_id:1\n"

# What the phone holds: remote path -> bytes. Names mirror what was seen on a real Android 11 phone.
PHONE = {
    "/sdcard/Download/.trashed-1797705897-Receipt 2026.pdf": b"%PDF-1.4 receipt",
    "/sdcard/DCIM/Camera/.trashed-1797705884-IMG_20261101_101010.jpg": b"\xff\xd8 photo A",
    "/sdcard/DCIM/Camera/.trashed-1797705885-IMG_20261101_101010.jpg": b"\xff\xd8 photo B",
    "/sdcard/Android/media/com.whatsapp/WhatsApp/.trash/IMG-20261102-WA0001.jpg": b"\xff\xd8 wa",
    "/sdcard/Android/media/com.whatsapp/WhatsApp/.trash/.nomedia": b"",
    "/sdcard/MIUI/Gallery/cloud/.trashBin/a1b2c3": b"miui",
    "/sdcard/Pictures/.Gallery2/recycle/xyz.jpg": b"huawei",
    "/sdcard/Documents/Trash Talk/notes.txt": b"not a bin",  # matches the broad search, is not a recycle bin
    "/sdcard/DCIM/Camera/IMG_live.jpg": b"current file",
}


def listing(files: dict[str, bytes]) -> str:
    return "".join(f"{len(b)}|1794909598|{p}\n" for p, b in files.items()) + "__RECOVERX_SEARCH_DONE__\n"


class FakePhone:
    def __init__(self, files: dict[str, bytes] | None = None, *, search_output: str | None = None,
                 fail: set[str] | None = None, devices: str = DEVICES) -> None:
        self.files = dict(PHONE if files is None else files)
        self.search_output = search_output
        self.fail = fail or set()
        self.devices = devices
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str], timeout: float) -> AdbResult:
        args = list(args)
        self.calls.append(args)
        if args[:1] == ["devices"]:
            return AdbResult(0, self.devices, "")
        cmd = args[2:] if args[0] == "-s" else args
        if cmd[:1] == ["shell"] and cmd[1] == SEARCH_COMMAND:
            return AdbResult(1, self.search_output if self.search_output is not None else listing(self.files), "")
        if cmd[:2] == ["pull", "-a"]:
            remote, local = cmd[2], Path(cmd[3])
            if remote in self.fail or remote not in self.files:
                return AdbResult(1, "", f"adb: error: failed to stat remote object '{remote}'")
            local.write_bytes(self.files[remote])  # real adb overwrites a file target
            return AdbResult(0, "1 file pulled", "")
        return AdbResult(1, "", "unknown")


def finder(phone: FakePhone) -> DeletedItemFinder:
    return DeletedItemFinder(AdbClient(runner=phone))


def test_classify_android_trash_and_recycle_bins():
    t = classify("/sdcard/Download/.trashed-1797705897-Receipt 2026.pdf", 10, 5)
    assert (t.source, t.original_name, t.erase_after, t.folder) == (
        DeletedSource.ANDROID_TRASH, "Receipt 2026.pdf", 1797705897, "Download")
    for path in ("/sdcard/Android/media/com.whatsapp/WhatsApp/.trash/x.jpg", "/sdcard/MIUI/Gallery/cloud/.trashBin/a",
                 "/sdcard/Android/.Trash/com.sec.android.gallery3d/b", "/sdcard/.FileManagerRecycler/c.pdf",
                 "/sdcard/Pictures/.Gallery2/recycle/d.jpg", "/sdcard/RecycleBin/e.doc",
                 "/storage/emulated/0/.RecycleBin/f.mp4"):
        it = classify(path, 1, 1)
        assert it is not None and it.source is DeletedSource.APP_RECYCLE_BIN, path
        assert it.erase_after is None
    # broad search hits that are not deleted items, and blocked areas
    for path in ("/sdcard/Documents/Trash Talk/notes.txt", "/sdcard/Music/recycle/song.mp3",
                 "/sdcard/DCIM/trashed-photo.jpg", "/sdcard/Android/data/com.app/.trash/x",
                 "/sdcard/Android/obb/.trash/x", "/data/data/com.app/.trashed-1-x", "/sdcard/x/.trash/.nomedia",
                 "/sdcard/.trashed-1-x/../../data/y"):
        assert classify(path, 1, 1) is None, path


def test_parse_listing_ignores_noise_and_duplicates():
    text = listing(PHONE) + "garbage\n12|x|/sdcard/a\n|1|/sdcard/b\n" + listing(PHONE) + "\r\n"
    items = parse_listing(text)
    assert len(items) == 6
    assert [i.source for i in items].count(DeletedSource.ANDROID_TRASH) == 3
    assert all("Trash Talk" not in i.remote_path and "IMG_live" not in i.remote_path for i in items)
    # a '|' inside a file name stays part of the path
    odd = parse_listing("3|7|/sdcard/Download/.trashed-99-a|b.pdf\n")
    assert odd[0].original_name == "a|b.pdf"


def test_search_command_is_fixed_and_prunes_app_private_areas():
    phone = FakePhone()
    items = finder(phone).scan("SER1")
    assert len(items) == 6
    shell = [c for c in phone.calls if "shell" in c][0]
    assert shell[:3] == ["-s", "SER1", "shell"] and shell[3] == SEARCH_COMMAND
    assert "-path /sdcard/Android/data -o -path /sdcard/Android/obb \\) -prune" in SEARCH_COMMAND


def test_search_that_did_not_finish_is_an_error_not_an_empty_result():
    with pytest.raises(AdbError, match="did not finish"):
        finder(FakePhone(search_output="")).scan("SER1")
    assert finder(FakePhone(files={})).scan("SER1") == []


def test_export_restores_original_names_without_overwriting(tmp_path):
    phone = FakePhone()
    items = finder(phone).scan("SER1")
    r = finder(phone).export("SER1", items, tmp_path, "case1_deleted")
    got = {f.local_path.relative_to(r.destination).as_posix(): f for f in r.files}
    assert set(got) == {
        "android_trash/Download/Receipt 2026.pdf",
        "android_trash/DCIM/Camera/IMG_20261101_101010.jpg",
        "android_trash/DCIM/Camera/IMG_20261101_101010_1.jpg",  # same original name twice: both kept
        "app_recycle_bin/Android/media/com.whatsapp/WhatsApp/.trash/IMG-20261102-WA0001.jpg",
        "app_recycle_bin/MIUI/Gallery/cloud/.trashBin/a1b2c3",
        "app_recycle_bin/Pictures/.Gallery2/recycle/xyz.jpg",
    }
    for f in r.files:
        data = PHONE[f.item.remote_path]
        assert f.local_path.read_bytes() == data and f.sha256 == hashlib.sha256(data).hexdigest()
    assert r.errors == []
    r2 = finder(phone).export("SER1", items[:1], tmp_path, "case1_deleted")
    assert r2.destination != r.destination


def test_failed_item_is_reported_and_leaves_no_file(tmp_path):
    items = finder(FakePhone()).scan("SER1")
    bad = items[0].remote_path
    r = finder(FakePhone(fail={bad})).export("SER1", items, tmp_path, "x")
    assert len(r.files) == len(items) - 1 and len(r.errors) == 1 and bad in r.errors[0]
    copied = [p.read_bytes() for p in r.destination.rglob("*") if p.is_file()]
    assert len(copied) == len(items) - 1 and PHONE[bad] not in copied  # no empty or partial file left behind


def test_export_refuses_paths_outside_shared_storage_before_copying(tmp_path):
    phone = FakePhone()
    evil = DeletedItem("/data/data/com.app/secret.db", 1, 1, DeletedSource.APP_RECYCLE_BIN, "secret.db")
    with pytest.raises(PathPolicyError):
        finder(phone).export("SER1", [evil], tmp_path, "x")
    not_normal = DeletedItem("/sdcard/DCIM/../Download/.trashed-1-a", 1, 1, DeletedSource.ANDROID_TRASH, "a")
    with pytest.raises(PathPolicyError):
        finder(phone).export("SER1", [not_normal], tmp_path, "x")
    assert not any("pull" in c for c in phone.calls) and list(tmp_path.iterdir()) == []


def test_cancel_stops_before_next_item(tmp_path):
    phone = FakePhone()
    items = finder(phone).scan("SER1")
    token = CancelToken()
    seen: list[str] = []

    def progress(msg: str) -> None:
        seen.append(msg)
        if len(seen) == 2:
            token.cancel()

    with pytest.raises(OperationCancelled):
        finder(phone).export("SER1", items, tmp_path, "x", progress=progress, cancel=token)
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert len(files) == 1  # the first item; the reserved second file was removed


def test_erase_text():
    it = DeletedItem("/sdcard/a/.trashed-100-x", 1, 1, DeletedSource.ANDROID_TRASH, "x", erase_after=100 + 5 * 86400)
    assert "(5 days left)" in erase_text(it, now=100)
    assert erase_text(it, now=100 + 6 * 86400).startswith("Overdue")
    assert erase_text(DeletedItem("/sdcard/.trash/x", 1, 1, DeletedSource.APP_RECYCLE_BIN, "x")) == "Decided by the app"


@pytest.fixture
def svc(data_dir: Path):
    cfg = AppConfig.load()
    cfg.operator_name = "tester"
    repo = Repository(cfg.db_path)
    cases = CaseService(repo, "tester")
    phone = FakePhone()
    android = AndroidService(repo, cfg, ExportService(repo, cfg), client=AdbClient(runner=phone))
    case = cases.create_case(customer_reference="Phone-1", device_reference="Infinix", authorized_by="Owner",
                             authorization_scope="Recover recently deleted photos", owner_authorization_confirmed=True)
    return repo, cases, android, case, phone


def test_service_scan_export_manifest_and_audit(svc, tmp_path):
    repo, cases, android, case, _ = svc
    items = android.scan_deleted_items(case.id, "SER1")
    result = android.export_deleted_items(case.id, "SER1", items, tmp_path, case.case_number)
    assert len(result.files) == 6
    with open(result.destination / "manifest.csv", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    receipt = next(r for r in rows if r["original_name"] == "Receipt 2026.pdf")
    assert receipt["source"] == "Android trash" and receipt["file"].replace("\\", "/") == "android_trash/Download/Receipt 2026.pdf"
    assert receipt["phone_path"].endswith(".trashed-1797705897-Receipt 2026.pdf")
    assert receipt["android_erases_after_utc"].startswith("2026-12-")
    assert receipt["sha256"] == hashlib.sha256(PHONE[receipt["phone_path"]]).hexdigest()
    exports = repo.query("SELECT * FROM exports WHERE case_id=?", (case.id,))
    assert len(exports) == 6 and all(e["export_kind"] == "adb_pull" for e in exports)
    actions = [r["action"] for r in repo.query("SELECT action FROM audit_logs WHERE case_id=? ORDER BY id", (case.id,))]
    assert actions[-3:] == ["adb_deleted_items_scanned", "adb_deleted_items_export_started",
                            "adb_deleted_items_exported"]


def test_service_requires_authorized_case_and_device(svc, tmp_path):
    repo, cases, android, case, phone = svc
    cases.close_case(case.id)
    with pytest.raises(AuthorizationError):
        android.scan_deleted_items(case.id, "SER1")
    with pytest.raises(AuthorizationError):
        android.export_deleted_items(case.id, "SER1", [], tmp_path, case.case_number)
    case2 = cases.create_case(customer_reference="P2", device_reference="x", authorized_by="O",
                              authorization_scope="s", owner_authorization_confirmed=True)
    phone.devices = "List of devices attached\nSER1  unauthorized usb:1-1\n"
    with pytest.raises(AdbError, match="Unauthorized"):
        android.scan_deleted_items(case2.id, "SER1")
    assert not any(c[2:3] == ["shell"] for c in phone.calls if len(c) > 2)


def test_case_report_states_what_was_recovered_from_the_trash(svc, tmp_path):
    from recoverx.reporting.model import build_case_report

    repo, cases, android, case, _ = svc
    items = android.scan_deleted_items(case.id, "SER1")
    android.export_deleted_items(case.id, "SER1", items[:2], tmp_path, case.case_number)
    report = build_case_report(repo, case.id, "tester")
    facts = " ".join(report.facts)
    assert "found 6 recently deleted item(s)" in facts
    assert "2 recently deleted item(s) were copied" in facts
    assert any("permanently deleted" in x for x in report.limitations)
