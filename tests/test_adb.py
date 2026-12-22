"""ADB parsing and export policy, using a fake runner (no phone required)."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path

import pytest

from recoverx.adb.adb_client import AdbClient, AdbResult
from recoverx.adb.device_manager import DeviceManager, DeviceState, parse_devices_output, parse_df, parse_getprop
from recoverx.adb.shared_storage_export import SharedStorageExporter, normalize_shared_path
from recoverx.core.errors import AdbError, AdbNotFoundError, PathPolicyError

DEVICES = """List of devices attached
R58M123ABC             device usb:1-1 product:beyond1 model:SM_G973F device:beyond1 transport_id:1
emulator-5554          offline transport_id:3
0123456789ABCDEF       unauthorized usb:1-2 transport_id:2
ZY22XYZ                no permissions (user in plugdev group; are your udev rules wrong?); see [http://developer.android.com/tools/device.html]
recov1                 recovery usb:1-4
"""

GETPROP = """[ro.product.manufacturer]: [samsung]
[ro.product.model]: [SM-G973F]
[ro.build.version.release]: [12]
[ro.build.version.sdk]: [31]
[ro.build.version.security_patch]: [2024-01-01]
"""

DF = """Filesystem     1K-blocks     Used Available Use% Mounted on
/dev/fuse      115298372 50171448  65126924  44% /storage/emulated
"""


def test_parse_devices_distinguishes_states():
    devs = parse_devices_output("* daemon not running; starting now at tcp:5037\n* daemon started successfully\n" + DEVICES)
    assert [(d.serial, d.state) for d in devs] == [
        ("R58M123ABC", DeviceState.AUTHORIZED),
        ("emulator-5554", DeviceState.OFFLINE),
        ("0123456789ABCDEF", DeviceState.UNAUTHORIZED),
        ("ZY22XYZ", DeviceState.NO_PERMISSIONS),
        ("recov1", DeviceState.RECOVERY),
    ]
    assert devs[0].model_hint == "SM G973F"
    assert parse_devices_output("List of devices attached\n\n") == []


def test_parse_getprop_and_df():
    props = parse_getprop(GETPROP + "garbage line\n[bad]\n")
    assert props["ro.product.model"] == "SM-G973F" and len(props) == 5
    assert parse_df(DF) == (115298372, 50171448, 65126924)
    assert parse_df("nonsense") is None


@pytest.mark.parametrize("path,expected", [
    ("/sdcard/DCIM", "/sdcard/DCIM"),
    ("/sdcard/DCIM/../Documents", "/sdcard/Documents"),
    ("/storage/emulated/0/Pictures/", "/storage/emulated/0/Pictures"),
    ("/sdcard/Android/media/com.whatsapp", "/sdcard/Android/media/com.whatsapp"),
])
def test_allowed_shared_paths(path, expected):
    assert normalize_shared_path(path) == expected


@pytest.mark.parametrize("path", [
    "/sdcard", "/sdcard/", "/storage/emulated/0",  # whole root
    "/sdcard/../data/data", "/data/data/com.app", "/storage/emulated/10/DCIM", "DCIM", "",
    "/sdcard/Android", "/sdcard/Android/data/com.app", "/sdcard/android/OBB/x", "/sdcard/DCIM\n; rm -rf /",
])
def test_refused_paths(path):
    with pytest.raises(PathPolicyError):
        normalize_shared_path(path)


class FakeAdb:
    """Records calls; simulates ``adb pull`` by creating files in the target."""

    def __init__(self, devices: str = DEVICES) -> None:
        self.calls: list[list[str]] = []
        self.devices = devices

    def __call__(self, args: Sequence[str], timeout: float) -> AdbResult:
        args = list(args)
        self.calls.append(args)
        if args[:1] == ["devices"]:
            return AdbResult(0, self.devices, "")
        cmd = args[2:] if args[0] == "-s" else args
        if cmd[:2] == ["shell", "getprop"]:
            return AdbResult(0, GETPROP, "")
        if cmd[:2] == ["shell", "df"]:
            return AdbResult(0, DF, "")
        if cmd[:1] == ["shell"] and cmd[1].startswith("find "):
            return AdbResult(0, "/sdcard/DCIM\n/sdcard/Documents\n/sdcard/Android\n", "")
        if cmd[:1] == ["pull"]:
            # Real adb (checked on a phone): a folder is copied *into* an existing local folder,
            # but *as* a local folder that does not exist yet.
            target = Path(cmd[-1])
            remote = cmd[-2]
            if target.exists():
                target = target / remote.rsplit("/", 1)[-1]
            target.mkdir()
            (target / "IMG_0001.jpg").write_bytes(b"photo-bytes")
            return AdbResult(0, "1 file pulled", "")
        return AdbResult(1, "", "unknown")


def test_device_manager_info_requires_authorized_state():
    mgr = DeviceManager(AdbClient(runner=FakeAdb()))
    info = mgr.device_info("R58M123ABC")
    assert (info.manufacturer, info.model, info.android_version, info.storage_free_kb) == ("samsung", "SM-G973F", "12", 65126924)
    with pytest.raises(AdbError, match="Unauthorized"):
        mgr.device_info("0123456789ABCDEF")
    with pytest.raises(AdbError, match="no longer connected"):
        mgr.device_info("missing")


def test_list_shared_folders_quotes_path():
    fake = FakeAdb()
    names = DeviceManager(AdbClient(runner=fake)).list_shared_folders("R58M123ABC")
    assert names == ["Android", "DCIM", "Documents"]
    assert fake.calls[-1][-1].startswith("find /sdcard/ ")


def test_export_pulls_into_new_folder_and_hashes(tmp_path):
    fake = FakeAdb()
    exp = SharedStorageExporter(AdbClient(runner=fake))
    r1 = exp.export("R58M123ABC", ["/sdcard/DCIM"], tmp_path, "case1")
    r2 = exp.export("R58M123ABC", ["/sdcard/DCIM"], tmp_path, "case1")
    assert r1.destination != r2.destination  # never reuses / overwrites
    assert len(r1.files) == 1 and r1.files[0].size == len(b"photo-bytes")
    # files land in <export>/DCIM/..., not <export>/DCIM/DCIM/...
    assert r1.files[0].local_path == r1.destination / "DCIM" / "IMG_0001.jpg"
    assert r1.files[0].sha256 == hashlib.sha256(b"photo-bytes").hexdigest()
    pull = [c for c in fake.calls if "pull" in c][0]
    assert pull[:4] == ["-s", "R58M123ABC", "pull", "-a"]


def test_export_validates_every_path_before_pulling(tmp_path):
    fake = FakeAdb()
    with pytest.raises(PathPolicyError):
        SharedStorageExporter(AdbClient(runner=fake)).export("S", ["/sdcard/DCIM", "/sdcard/Android/data"], tmp_path, "x")
    assert not any("pull" in c for c in fake.calls)
    assert list(tmp_path.iterdir()) == []


def test_missing_adb_gives_clear_error():
    with pytest.raises(AdbNotFoundError, match="Platform-Tools"):
        AdbClient(None)


def test_two_folders_with_the_same_name_do_not_merge(tmp_path):
    fake = FakeAdb()
    r = SharedStorageExporter(AdbClient(runner=fake)).export(
        "R58M123ABC", ["/sdcard/DCIM", "/sdcard/Android/media/com.app/DCIM"], tmp_path, "case1")
    assert sorted(f.local_path.relative_to(r.destination).as_posix() for f in r.files) == [
        "DCIM/IMG_0001.jpg", "DCIM_1/IMG_0001.jpg"]


def test_android_media_is_offered_when_present(data_dir):
    from recoverx.core.config import AppConfig
    from recoverx.database.repository import Repository
    from recoverx.services.android_service import AndroidService
    from recoverx.services.case_service import CaseService
    from recoverx.services.export_service import ExportService

    def runner(media: bool):
        def run(args, timeout):
            cmd = list(args)[2:] if args[0] == "-s" else list(args)
            if cmd[:1] == ["shell"] and cmd[1].startswith("find /sdcard/ "):
                return AdbResult(0, "/sdcard/DCIM\n/sdcard/Android\n/sdcard/Download\n", "")
            if cmd[:1] == ["shell"] and cmd[1] == "test -d /sdcard/Android/media && echo yes":
                return AdbResult(0 if media else 1, "yes\n" if media else "", "")
            return AdbResult(1, "", "unknown")
        return run

    cfg = AppConfig.load()
    repo = Repository(cfg.db_path)
    case = CaseService(repo, "t").create_case(customer_reference="c", device_reference="d", authorized_by="o",
                                              authorization_scope="s", owner_authorization_confirmed=True)
    with_media = AndroidService(repo, cfg, ExportService(repo, cfg), client=AdbClient(runner=runner(True)))
    assert with_media.shared_folders(case.id, "S") == ["Android", "Android/media", "DCIM", "Download"]
    without = AndroidService(repo, cfg, ExportService(repo, cfg), client=AdbClient(runner=runner(False)))
    assert without.shared_folders(case.id, "S") == ["Android", "DCIM", "Download"]
    assert normalize_shared_path("/sdcard/Android/media") == "/sdcard/Android/media"



def test_run_cancellable_drains_large_output_without_deadlock():
    """A multi-file adb pull prints a line per file. Reading only after exit deadlocked once the pipe was full
    (seen on a real phone: stuck after ~40 of 400 thumbnails). A real child process with 200 KB of output must end."""
    import sys
    import time

    client = AdbClient(Path(sys.executable))
    t0 = time.monotonic()
    res = client.run_cancellable(["-c", "import sys; [print('x' * 99) for _ in range(2000)]; "
                                        "sys.stderr.write('e' * 50000)"], serial=None)
    assert res.returncode == 0 and len(res.stdout) >= 200_000 and len(res.stderr) == 50_000
    assert time.monotonic() - t0 < 30


def test_run_cancellable_still_cancels():
    import sys
    import threading

    from recoverx.core.errors import OperationCancelled
    from recoverx.utils.cancel import CancelToken

    token = CancelToken()
    threading.Timer(0.5, token.cancel).start()
    with pytest.raises(OperationCancelled):
        AdbClient(Path(sys.executable)).run_cancellable(["-c", "import time; time.sleep(60)"], serial=None,
                                                        cancel=token)
