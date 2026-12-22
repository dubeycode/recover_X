"""Device detection and information through standard ADB interfaces only.

Only properties exposed by ``getprop`` to the ``shell`` user are read. No
credentials are requested and nothing is installed on the device.
"""

from __future__ import annotations

import logging
import re
import shlex
from dataclasses import dataclass, field
from enum import Enum

from recoverx.adb.adb_client import AdbClient
from recoverx.core.errors import AdbError

log = logging.getLogger(__name__)


class DeviceState(str, Enum):
    AUTHORIZED = "authorized"  # adb state "device"
    UNAUTHORIZED = "unauthorized"  # USB debugging prompt not accepted on the phone
    OFFLINE = "offline"
    NO_PERMISSIONS = "no_permissions"
    RECOVERY = "recovery"
    SIDELOAD = "sideload"
    BOOTLOADER = "bootloader"
    OTHER = "other"

    @property
    def label(self) -> str:
        return {
            "authorized": "Authorized",
            "unauthorized": "Unauthorized - accept the USB debugging prompt on the phone",
            "offline": "Offline - reconnect the cable or restart adb",
            "no_permissions": "No permissions (USB driver/udev issue)",
            "recovery": "Recovery mode",
            "sideload": "Sideload mode",
            "bootloader": "Bootloader",
            "other": "Unknown state",
        }[self.value]


_STATE_MAP = {
    "device": DeviceState.AUTHORIZED,
    "unauthorized": DeviceState.UNAUTHORIZED,
    "offline": DeviceState.OFFLINE,
    "no permissions": DeviceState.NO_PERMISSIONS,
    "recovery": DeviceState.RECOVERY,
    "sideload": DeviceState.SIDELOAD,
    "bootloader": DeviceState.BOOTLOADER,
}
_LINE = re.compile(
    r"^(?P<serial>\S+)\s+(?P<state>no permissions|device|unauthorized|offline|recovery|sideload|bootloader|"
    r"host|authorizing|connecting|rescue)\b(?P<rest>.*)$"
)
_GETPROP = re.compile(r"^\[(?P<k>[^\]]+)\]:\s*\[(?P<v>.*)\]\s*$")

SHARED_STORAGE_ROOT = "/sdcard"


@dataclass
class AndroidDevice:
    serial: str
    state: DeviceState
    raw_state: str
    attributes: dict[str, str] = field(default_factory=dict)  # model:, product:, transport_id: ...

    @property
    def model_hint(self) -> str:
        return self.attributes.get("model", "").replace("_", " ")


@dataclass
class DeviceInfo:
    serial: str
    manufacturer: str
    model: str
    android_version: str
    sdk_level: str
    security_patch: str
    storage_total_kb: int | None = None
    storage_used_kb: int | None = None
    storage_free_kb: int | None = None


def parse_devices_output(text: str) -> list[AndroidDevice]:
    devices: list[AndroidDevice] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("List of devices", "*", "adb server", "daemon")):
            continue
        m = _LINE.match(line)
        if not m:
            parts = line.split()
            if len(parts) >= 2:
                devices.append(AndroidDevice(parts[0], DeviceState.OTHER, parts[1]))
            continue
        attrs: dict[str, str] = {}
        for token in m.group("rest").split():
            if ":" in token:
                k, _, v = token.partition(":")
                attrs[k] = v
        raw = m.group("state")
        devices.append(AndroidDevice(m.group("serial"), _STATE_MAP.get(raw, DeviceState.OTHER), raw, attrs))
    return devices


def parse_getprop(text: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for line in text.splitlines():
        m = _GETPROP.match(line.strip())
        if m:
            props[m.group("k")] = m.group("v")
    return props


def parse_df(text: str) -> tuple[int, int, int] | None:
    """Parse ``df -k`` output; returns (total_kb, used_kb, available_kb)."""
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) < 2:
        return None
    tokens = " ".join(lines[1:]).split()
    if len(tokens) < 6:
        return None
    try:
        return int(tokens[-5]), int(tokens[-4]), int(tokens[-3])
    except ValueError:
        return None


class DeviceManager:
    def __init__(self, client: AdbClient) -> None:
        self.client = client

    def list_devices(self) -> list[AndroidDevice]:
        return parse_devices_output(self.client.run(["devices", "-l"]))

    def ensure_authorized(self, serial: str) -> None:
        """Raise ``AdbError`` unless ``serial`` is connected with accepted USB debugging."""
        self._require_authorized(serial)

    def _require_authorized(self, serial: str) -> None:
        for d in self.list_devices():
            if d.serial == serial:
                if d.state is not DeviceState.AUTHORIZED:
                    raise AdbError(f"Device {serial} is {d.state.label}.")
                return
        raise AdbError(f"Device {serial} is no longer connected.")

    def device_info(self, serial: str) -> DeviceInfo:
        self._require_authorized(serial)
        props = parse_getprop(self.client.run(["shell", "getprop"], serial=serial))
        info = DeviceInfo(
            serial=serial,
            manufacturer=props.get("ro.product.manufacturer", ""),
            model=props.get("ro.product.model", ""),
            android_version=props.get("ro.build.version.release", ""),
            sdk_level=props.get("ro.build.version.sdk", ""),
            security_patch=props.get("ro.build.version.security_patch", ""),
        )
        try:
            df = parse_df(self.client.run(["shell", "df", "-k", SHARED_STORAGE_ROOT + "/"], serial=serial, check=False))
            if df:
                info.storage_total_kb, info.storage_used_kb, info.storage_free_kb = df
        except AdbError as exc:
            log.warning("df failed", extra={"fields": {"error": str(exc)}})
        return info

    def folder_exists(self, serial: str, path: str) -> bool:
        """True if ``path`` (an allowed shared-storage path) is a folder on the device."""
        from recoverx.adb.shared_storage_export import normalize_shared_path

        target = normalize_shared_path(path)
        out = self.client.run(["shell", f"test -d {shlex.quote(target)} && echo yes"], serial=serial, check=False)
        return out.strip() == "yes"

    def list_shared_folders(self, serial: str, path: str = SHARED_STORAGE_ROOT) -> list[str]:
        """Top-level folder names below ``path`` in shared storage."""
        from recoverx.adb.shared_storage_export import normalize_shared_path

        target = path if path == SHARED_STORAGE_ROOT else normalize_shared_path(path)
        out = self.client.run(
            ["shell", f"find {shlex.quote(target + '/')} -mindepth 1 -maxdepth 1 -type d 2>/dev/null"],
            serial=serial, check=False,
        )
        names = []
        for line in out.splitlines():
            name = line.strip().rstrip("/").rsplit("/", 1)[-1]
            if name and name not in (".", ".."):
                names.append(name)
        return sorted(set(names), key=str.casefold)
