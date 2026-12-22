"""Android Device Analysis: probe, read-only, how deep this phone lets RecoverX go.

"Raw recovery" needs the bytes of the data partition. Instead of only stating
why that is impossible over USB, this module *asks the phone*, with one fixed
command made of read-only probes:

- who ADB runs as (``id``) and the SELinux mode (``getenforce``);
- whether a ``su`` binary exists (it is never executed);
- the filesystem of ``/data`` (``/proc/mounts``);
- a one-sector **read** attempt of the userdata block device into ``/dev/null``
  (``dd`` with ``of=/dev/null``: nothing is written to the phone);
- encryption and bootloader properties (``getprop``).

The answers are evidence for the Device Analysis report: e.g. "reading
/dev/block/by-name/userdata: Permission denied" proves that no tool can do a raw
scan of this phone over plain ADB.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from recoverx.adb.adb_client import AdbClient
from recoverx.adb.device_manager import parse_getprop
from recoverx.engines.recovery.analysis import ANDROID_LIMITS, AnalysisReport, Capability

_MARK = "__RX_PROBE_"
#: Fixed text only. Every probe is read-only; dd reads one block and discards it.
PROBE_COMMAND = "; ".join([
    f"echo {_MARK}id; id",
    f"echo {_MARK}selinux; getenforce 2>&1",
    f"echo {_MARK}su; for p in /system/bin/su /system/xbin/su /sbin/su /su/bin/su /debug_ramdisk/su; "
    "do [ -e $p ] && echo $p; done; command -v su 2>/dev/null",
    f"echo {_MARK}mounts; grep -E ' /data ' /proc/mounts 2>&1",
    f"echo {_MARK}userdata; for p in /dev/block/by-name/userdata /dev/block/bootdevice/by-name/userdata; "
    "do [ -e $p ] && { echo PATH=$p; dd if=$p of=/dev/null bs=4096 count=1 2>&1; echo RC=$?; break; }; done",
    f"echo {_MARK}blockdir; ls /dev/block/ 2>&1 | head -n 5",
    f"echo {_MARK}end",
])
_PROPS = ("ro.crypto.type", "ro.crypto.state", "ro.boot.verifiedbootstate", "ro.boot.flash.locked",
          "ro.boot.vbmeta.device_state", "ro.build.type", "ro.debuggable", "ro.build.version.release",
          "ro.build.version.sdk", "ro.product.manufacturer", "ro.product.model", "ro.secure")


@dataclass
class ProbeResult:
    props: dict[str, str] = field(default_factory=dict)
    shell_identity: str = ""
    selinux: str = ""
    su_paths: list[str] = field(default_factory=list)
    data_mount: str = ""
    data_fs: str = ""
    userdata_path: str = ""
    userdata_read: str = ""  # "ok", "denied", "missing", "error: ..."
    userdata_output: str = ""
    block_listing: str = ""
    complete: bool = False


def parse_probe(text: str) -> ProbeResult:
    sections: dict[str, list[str]] = {}
    current = None
    for line in text.replace("\r", "").splitlines():
        if line.startswith(_MARK):
            current = line[len(_MARK):].strip()
            sections[current] = []
        elif current:
            sections[current].append(line)
    r = ProbeResult(complete="end" in sections)
    r.shell_identity = " ".join(sections.get("id", [])).strip()
    r.selinux = " ".join(sections.get("selinux", [])).strip()
    r.su_paths = sorted({s.strip() for s in sections.get("su", []) if s.strip().startswith("/")})
    mount = next((m for m in sections.get("mounts", []) if " /data " in m), "")
    r.data_mount = mount.strip()
    parts = mount.split()
    r.data_fs = parts[2] if len(parts) >= 3 else ""
    ud = sections.get("userdata", [])
    joined = "\n".join(ud)
    r.userdata_output = joined.strip()[:500]
    path = next((l[5:] for l in ud if l.startswith("PATH=")), "")
    r.userdata_path = path
    rc = next((l[3:] for l in ud if l.startswith("RC=")), "")
    if not path:
        r.userdata_read = "missing"
    elif rc == "0":
        r.userdata_read = "ok"
    elif re.search(r"permission denied|operation not permitted", joined, re.IGNORECASE):
        r.userdata_read = "denied"
    else:
        r.userdata_read = "error: " + (joined.splitlines()[-2] if len(joined.splitlines()) > 1 else joined)[:200]
    r.block_listing = "\n".join(sections.get("blockdir", [])).strip()[:300]
    return r


class CapabilityProber:
    def __init__(self, client: AdbClient) -> None:
        self.client = client

    def probe(self, serial: str, *, timeout: float = 60.0) -> ProbeResult:
        out = self.client.run(["shell", PROBE_COMMAND], serial=serial, timeout=timeout, check=False)
        result = parse_probe(out)
        props = parse_getprop(self.client.run(["shell", "getprop"], serial=serial, timeout=timeout, check=False))
        result.props = {k: props[k] for k in _PROPS if k in props}
        return result


def _answer(r: ProbeResult) -> str:
    """The phone's own words for the raw read attempt (the dd error line)."""
    lines = [l for l in r.userdata_output.splitlines() if l and not l.startswith(("PATH=", "RC="))]
    return lines[0] if lines else r.userdata_read


def _bootloader(p: dict[str, str]) -> str:
    if p.get("ro.boot.flash.locked") == "1" or p.get("ro.boot.vbmeta.device_state") == "locked" or \
            p.get("ro.boot.verifiedbootstate") == "green":
        return "locked"
    if p.get("ro.boot.flash.locked") == "0" or p.get("ro.boot.vbmeta.device_state") == "unlocked" or \
            p.get("ro.boot.verifiedbootstate") in ("orange", "yellow"):
        return "unlocked"
    return "unknown"


def report_from_probe(r: ProbeResult) -> AnalysisReport:
    p = r.props
    rep = AnalysisReport("android_adb")
    crypto = p.get("ro.crypto.type", "")
    boot = _bootloader(p)
    rooted = bool(r.su_paths)
    rep.facts = {
        "Device": f"{p.get('ro.product.manufacturer', '')} {p.get('ro.product.model', '')}".strip() or "unknown",
        "Android": f"{p.get('ro.build.version.release', '?')} (SDK {p.get('ro.build.version.sdk', '?')})",
        "ADB runs as": r.shell_identity.split(" groups=")[0] or "unknown",
        "SELinux": r.selinux or "unknown",
        "Encryption": {"file": "file-based (FBE, per-file keys)", "block": "full-disk (FDE)"}.get(crypto, crypto or "not reported")
                      + (f", state {p['ro.crypto.state']}" if p.get("ro.crypto.state") else ""),
        "Bootloader": boot + (f" (verified boot: {p['ro.boot.verifiedbootstate']})" if p.get("ro.boot.verifiedbootstate") else ""),
        "Root (su binary)": ", ".join(r.su_paths) if rooted else "not present",
        "/data filesystem": r.data_fs or "not readable",
        "Raw read of userdata": {
            "ok": f"READ SUCCEEDED ({r.userdata_path})",
            "denied": f"Permission denied ({r.userdata_path})",
            "missing": "no userdata block device visible to ADB",
        }.get(r.userdata_read, r.userdata_read),
    }
    raw_ok = r.userdata_read == "ok"
    caps = rep.capabilities
    caps.append(Capability("Logical: current files in shared storage", True, "adb pull of existing files."))
    caps.append(Capability("Backup Recovery: Android trash and app recycle bins", True,
                           "Copies that still exist as files (about 30 days)."))
    caps.append(Capability("Deleted-photo search (thumbnails, caches, hidden files)", True,
                           "Logical: previews whose photo is no longer in the gallery; small images only."))
    caps.append(Capability(
        "Raw acquisition of the data partition (needed for Quick/Deep Scan)", raw_ok,
        f"The phone answered the read test with: {_answer(r)}."
        if not raw_ok else "The block device is readable by ADB (unusual; rooted/engineering build)."))
    if crypto == "file":
        caps.append(Capability(
            "Recovering permanently deleted files from internal storage", False,
            "File-based encryption: each deleted file's key is destroyed with it, so even a full raw image would "
            "contain only ciphertext for those files, and TRIM lets the flash erase the freed blocks."))
    elif crypto == "block":
        caps.append(Capability("Recovering permanently deleted files from internal storage", raw_ok,
                               "Full-disk encryption: a raw image would need the unlocked device's key."))
    if boot == "locked":
        rep.notes.append("Bootloader is locked. Rooting would need unlocking it, and unlocking erases all user data – "
                         "the deleted files with it. RecoverX never suggests it.")
    if rooted:
        rep.notes.append("A su binary exists. RecoverX does not use root; with file-based encryption a raw image would "
                         "still not contain readable deleted files.")
    rep.notes += [f"{title}: {text}" for title, text in ANDROID_LIMITS]
    if not r.complete:
        rep.notes.insert(0, "The probe did not finish completely; some facts may be missing.")
    return rep
