"""One-click set-up of ``adb`` on a PC that does not have it.

Google's licence does not allow others to pass its Platform-Tools on, so the portable package cannot contain them.
RecoverX instead downloads the official package from Google after the user agreed. Exactly one version is accepted: the
ZIP must have the checksum below, whether it was downloaded here or by hand. Only the three files ``adb`` needs, and
Google's notices, are unpacked. This is the only network access of RecoverX itself.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

from recoverx.core.errors import AdbError
from recoverx.utils.cancel import NEVER, CancelToken

log = logging.getLogger(__name__)

VERSION = "37.0.3"
URL = f"https://dl.google.com/android/repository/platform-tools_r{VERSION}-win.zip"
SHA256 = "89d108360a3bf2924d3bea837239edaccc22fd6ff5befd3787c4348a9fe4f09d"
SIZE = 8_188_601
TERMS_URL = "https://developer.android.com/tools/releases/platform-tools"
FILES = ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll", "NOTICE.txt")


class AdbSetupError(AdbError):
    code = "ADB_SETUP_FAILED"


def supported() -> bool:
    return sys.platform == "win32"


def installed_adb(data_dir: Path) -> Path:
    """Where ``install`` puts adb (it may not exist yet)."""
    return data_dir / "platform-tools" / VERSION / "adb.exe"


def install(data_dir: Path, zip_path: Path | None = None, *, progress: Callable[[str], None] | None = None,
            cancel: CancelToken = NEVER) -> Path:
    """Download the package (or take ``zip_path``), check it and unpack it. Returns the path of ``adb.exe``."""
    target = installed_adb(data_dir).parent
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="setup_", dir=target.parent, ignore_cleanup_errors=True) as tmp:
            if zip_path is None:
                zip_path = Path(tmp) / "platform-tools.zip"
                _download(zip_path, progress, cancel)
            if zip_path.stat().st_size != SIZE or hashlib.sha256(zip_path.read_bytes()).hexdigest() != SHA256:
                raise AdbSetupError(f"This is not the expected file, so it was not used. RecoverX needs exactly {URL}")
            unpacked = Path(tmp) / "files"
            unpacked.mkdir()
            with zipfile.ZipFile(zip_path) as z:
                for name in FILES:
                    with z.open(f"platform-tools/{name}") as src, open(unpacked / name, "wb") as out:
                        shutil.copyfileobj(src, out)
            cancel.raise_if_cancelled()
            if target.exists():  # left over from an incomplete or damaged set-up
                shutil.rmtree(target)
            os.replace(unpacked, target)
    except (OSError, KeyError, zipfile.BadZipFile) as exc:
        log.warning("adb set-up failed: %s", exc)
        raise AdbSetupError(f"The phone connection could not be set up: {exc}") from exc
    return installed_adb(data_dir)


def _download(path: Path, progress: Callable[[str], None] | None, cancel: CancelToken) -> None:
    done, shown = 0, -1
    try:
        with urllib.request.urlopen(URL, timeout=30) as response, open(path, "wb") as out:
            while block := response.read(64 * 1024):
                cancel.raise_if_cancelled()
                done += len(block)
                if done > SIZE:
                    break  # not the expected file; the checksum refuses it
                out.write(block)
                percent = 100 * done // SIZE
                if progress and percent // 5 != shown:
                    shown = percent // 5
                    progress(f"Downloading from Google… {percent} %")
    except OSError as exc:  # includes URLError, time-outs and certificate problems
        raise AdbSetupError(
            f"The download from Google did not work ({getattr(exc, 'reason', exc)}). Check the internet connection and "
            f"try again, or open {URL} in a browser and choose the downloaded ZIP file in RecoverX.") from exc
