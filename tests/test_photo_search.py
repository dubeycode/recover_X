"""Deleted-photo search (adb/deep_scan.py) and Android Device Analysis, against a simulated Android 11 phone."""

from __future__ import annotations

import csv
import posixpath
from collections.abc import Sequence
from pathlib import Path

import pytest
from conftest import make_jpeg

from recoverx.adb.adb_client import AdbClient, AdbResult
from recoverx.adb.capabilities import PROBE_COMMAND, parse_probe, report_from_probe
from recoverx.adb.deep_scan import (
    DEEP_SEARCH_COMMAND, IMAGES_QUERY, SDK_COMMAND, VIDEOS_QUERY, DeepScanner, Origin,
)
from recoverx.core.config import AppConfig
from recoverx.database.repository import Repository
from recoverx.services.android_service import AndroidService
from recoverx.services.case_service import CaseService
from recoverx.services.export_service import ExportService

DEVICES = "List of devices attached\nSER1  device product:X675 model:Infinix_X675 transport_id:1\n"
GALLERY_PHOTO = make_jpeg(320, 240, seed=101)  # photo 101 still in the gallery
GALLERY_THUMB = make_jpeg(160, 120, seed=101)  # its thumbnail (same picture, smaller)
GONE_THUMB = make_jpeg(160, 120, seed=202)  # thumbnail of photo 202, which was deleted
TRASHED = make_jpeg(300, 200, seed=303)
STATUS_UNKNOWN = make_jpeg(200, 200, seed=404)

PHONE = {
    "/sdcard/DCIM/Camera/IMG_101.jpg": GALLERY_PHOTO,
    "/sdcard/Pictures/.thumbnails/101.jpg": GALLERY_THUMB,
    "/sdcard/Pictures/.thumbnails/202.jpg": GONE_THUMB,
    "/sdcard/DCIM/Camera/.trashed-1799999999-IMG_303.jpg": TRASHED,
    "/sdcard/Android/media/com.whatsapp/WhatsApp/Media/.Statuses/same.jpg": GALLERY_THUMB,
    "/sdcard/Android/media/com.whatsapp/WhatsApp/Media/.Statuses/other.jpg": STATUS_UNKNOWN,
    "/sdcard/Android/data/com.secret/cache/x.jpg": make_jpeg(seed=9),  # app-private: never listed or read
}
MEDIA_ROWS = "Row: 0 _id=101, _size=%d, _data=/storage/emulated/0/DCIM/Camera/IMG_101.jpg\n" % len(GALLERY_PHOTO)
PROBE_OUTPUT = (
    "__RX_PROBE_id\nuid=2000(shell) gid=2000(shell) groups=2000(shell) context=u:r:shell:s0\n"
    "__RX_PROBE_selinux\nEnforcing\n__RX_PROBE_su\n__RX_PROBE_mounts\n"
    "/dev/block/dm-6 /data f2fs rw,lazytime,seclabel,nosuid,nodev 0 0\n"
    "__RX_PROBE_userdata\nPATH=/dev/block/by-name/userdata\n"
    "dd: /dev/block/by-name/userdata: Permission denied\nRC=1\n"
    "__RX_PROBE_blockdir\nls: /dev/block/: Permission denied\n__RX_PROBE_end\n")
GETPROP = ("[ro.crypto.type]: [file]\n[ro.crypto.state]: [encrypted]\n[ro.boot.verifiedbootstate]: [green]\n"
           "[ro.boot.flash.locked]: [1]\n[ro.product.manufacturer]: [INFINIX]\n[ro.product.model]: [Infinix X675]\n"
           "[ro.build.version.release]: [11]\n[ro.build.version.sdk]: [30]\n")


def listing(files: dict[str, bytes]) -> str:
    shown = {p: b for p, b in files.items() if not p.startswith("/sdcard/Android/data/")}
    hits = [p for p in shown if "/." in p or "trash" in p.lower()]
    return "".join(f"{len(shown[p])}|1794909598|{p}\n" for p in hits) + "__RECOVERX_DEEP_SCAN_DONE__\n"


class FakePhone:
    def __init__(self) -> None:
        self.files = dict(PHONE)
        self.pulled: list[str] = []
        self.shell: list[str] = []

    def __call__(self, args: Sequence[str], timeout: float) -> AdbResult:
        args = list(args)
        if args[:1] == ["devices"]:
            return AdbResult(0, DEVICES, "")
        cmd = args[2:] if args[0] == "-s" else args
        if cmd[0] == "shell":
            line = cmd[1]
            self.shell.append(line)
            if line == SDK_COMMAND:
                return AdbResult(0, "30\n", "")
            if line == IMAGES_QUERY:
                return AdbResult(0, MEDIA_ROWS, "")
            if line == VIDEOS_QUERY:
                return AdbResult(0, "No result found.\n", "")
            if line == DEEP_SEARCH_COMMAND:
                return AdbResult(1, listing(self.files), "")
            if line == PROBE_COMMAND:
                return AdbResult(0, PROBE_OUTPUT, "")
            if line == "getprop":
                return AdbResult(0, GETPROP, "")
            return AdbResult(0, "", "")
        if cmd[:2] == ["pull", "-a"]:
            remotes, local = cmd[2:-1], Path(cmd[-1])
            for r in remotes:
                assert not r.startswith("/sdcard/Android/data/"), "app-private data must never be read"
                self.pulled.append(r)
                target = local / posixpath.basename(r) if local.is_dir() else local
                target.write_bytes(self.files[r])
            return AdbResult(0, f"{len(remotes)} files pulled", "")
        return AdbResult(1, "", "unknown")


def test_search_keeps_gallery_copies_apart_and_labels_evidence(tmp_path):
    phone = FakePhone()
    result = DeepScanner(AdbClient(runner=phone)).run("SER1", tmp_path, "search")
    by_path = {i.remote_path: i for i in result.items}
    gone = by_path["/sdcard/Pictures/.thumbnails/202.jpg"]
    assert gone.origin is Origin.DELETED_PREVIEW and gone.in_gallery is False
    assert gone.evidence[1] == "partially_recoverable"
    trash = by_path["/sdcard/DCIM/Camera/.trashed-1799999999-IMG_303.jpg"]
    assert trash.evidence[1] == "backup_available" and trash.local_path.read_bytes() == TRASHED
    same = by_path["/sdcard/Android/media/com.whatsapp/WhatsApp/Media/.Statuses/same.jpg"]
    assert same.in_gallery is True and same.evidence[1] is None  # a copy of a photo that still exists
    other = by_path["/sdcard/Android/media/com.whatsapp/WhatsApp/Media/.Statuses/other.jpg"]
    assert other.in_gallery is False and other.evidence[1] is None  # not in gallery is not proof of deletion
    assert "/sdcard/Pictures/.thumbnails/101.jpg" not in by_path  # gallery thumbnail: used for matching only
    assert result.gallery_photos == 1 and not result.errors
    assert not (tmp_path / "search" / "_incoming").exists()


def test_probe_parsing_and_report_prove_no_raw_access():
    probe = parse_probe(PROBE_OUTPUT)
    assert probe.userdata_read == "denied" and probe.data_fs == "f2fs" and probe.su_paths == []
    assert probe.shell_identity.startswith("uid=2000(shell)") and probe.complete
    probe.props = {"ro.crypto.type": "file", "ro.boot.flash.locked": "1", "ro.boot.verifiedbootstate": "green"}
    rep = report_from_probe(probe)
    raw = next(c for c in rep.capabilities if c.method.startswith("Raw acquisition"))
    assert raw.available is False and "Permission denied" in raw.detail
    assert rep.facts["Bootloader"].startswith("locked") and "FBE" in rep.facts["Encryption"]
    assert any("unlocking erases all user data" in n for n in rep.notes)


def test_probe_command_is_read_only():
    # dd only reads the block device (of=/dev/null); su is looked up, never executed.
    assert "of=/dev/null" in PROBE_COMMAND and "count=1" in PROBE_COMMAND
    for forbidden in ("su -c", "su 0", " rm ", "of=/dev/block", "setprop", "reboot", "> /", "mount -o"):
        assert forbidden not in PROBE_COMMAND


@pytest.fixture
def service(data_dir):
    cfg = AppConfig.load()
    repo = Repository(cfg.db_path)
    case = CaseService(repo, "t").create_case(customer_reference="Owner", device_reference="Infinix",
                                              authorized_by="Owner", authorization_scope="own phone",
                                              owner_authorization_confirmed=True)
    phone = FakePhone()
    exports = ExportService(repo, cfg)
    return AndroidService(repo, cfg, exports, AdbClient(runner=phone)), case, exports, phone


def test_service_device_analysis_and_search_are_audited(service, tmp_path):
    svc, case, exports, phone = service
    _, report = svc.device_analysis(case.id, "SER1")
    assert report.facts["Raw read of userdata"].startswith("Permission denied")
    result = svc.deleted_photo_search(case.id, "SER1", tmp_path, case.case_number)
    manifest = list(csv.DictReader(open(result.destination / "manifest.csv", encoding="utf-8")))
    statuses = sorted(r["recovery_status"] for r in manifest)
    assert statuses == ["", "", "backup_available", "partially_recoverable"]
    copies = exports.phone_copies(case.id)
    assert copies[0]["kind"] == "photo_search" and copies[0]["files"] == 2
