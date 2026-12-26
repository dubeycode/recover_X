"""Thin, testable wrapper around the official ``adb`` executable.

Commands are passed as argument lists (never through a local shell). Remote
shell commands are built only from fixed strings and ``shlex.quote``-escaped
values. A ``runner`` can be injected so tests do not need a real device.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from recoverx.adb.platform_tools import installed_adb
from recoverx.core.errors import AdbError, AdbNotFoundError
from recoverx.utils.cancel import NEVER, CancelToken

log = logging.getLogger(__name__)

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW


@dataclass
class AdbResult:
    returncode: int
    stdout: str
    stderr: str


Runner = Callable[[Sequence[str], float], AdbResult]


def locate_adb(configured: str = "", data_dir: Path | None = None) -> Path | None:
    """Configured path > tools/adb.exe > PATH > default Android SDK location > set up by RecoverX in ``data_dir``."""
    candidates: list[Path] = []
    if configured:
        candidates.append(Path(configured))
    candidates.append(Path(__file__).resolve().parents[2] / "tools" / ("adb.exe" if sys.platform == "win32" else "adb"))
    on_path = shutil.which("adb")
    if on_path:
        candidates.append(Path(on_path))
    for env in ("ANDROID_SDK_ROOT", "ANDROID_HOME"):
        if os.environ.get(env):
            candidates.append(Path(os.environ[env]) / "platform-tools" / "adb.exe")
    if os.environ.get("LOCALAPPDATA"):
        candidates.append(Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk" / "platform-tools" / "adb.exe")
    if data_dir is not None:
        candidates.append(installed_adb(data_dir))
    return next((c for c in candidates if c.is_file()), None)


def _subprocess_runner(adb: Path) -> Runner:
    def run(args: Sequence[str], timeout: float) -> AdbResult:
        try:
            cp = subprocess.run(
                [str(adb), *args], capture_output=True, timeout=timeout, creationflags=_NO_WINDOW,
                encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as exc:
            raise AdbError(f"adb {' '.join(args[:3])} timed out after {timeout:.0f}s") from exc
        except OSError as exc:
            raise AdbError(f"Could not start adb: {exc}") from exc
        return AdbResult(cp.returncode, cp.stdout or "", cp.stderr or "")

    return run


class AdbClient:
    def __init__(self, adb_path: Path | None = None, *, runner: Runner | None = None, timeout: float = 20.0) -> None:
        self.adb_path = adb_path
        if runner is None:
            if adb_path is None:
                raise AdbNotFoundError(
                    "The phone connection is not set up on this computer (adb from Google's Platform-Tools is missing). "
                    "Open Android Devices and click “Set up phone connection”."
                )
            runner = _subprocess_runner(adb_path)
        self._runner = runner
        self.timeout = timeout

    def run(self, args: Sequence[str], *, serial: str | None = None, timeout: float | None = None, check: bool = True) -> str:
        full = ["-s", serial, *args] if serial else list(args)
        res = self._runner(full, timeout or self.timeout)
        if check and res.returncode != 0:
            msg = (res.stderr or res.stdout).strip() or f"exit code {res.returncode}"
            raise AdbError(f"adb {' '.join(args[:2])} failed: {msg}")
        return res.stdout

    def run_cancellable(self, args: Sequence[str], *, serial: str | None, cancel: CancelToken = NEVER,
                        poll: float = 0.25) -> AdbResult:
        """Run a long command (e.g. ``pull``); kill it if the operator cancels.

        Output is read *while* the command runs (``communicate`` with a timeout, retried). A multi-file ``adb pull``
        prints one line per file; waiting for the exit before reading filled the 4 KiB Windows pipe after ~40 files
        and adb blocked forever (seen on a real phone pulling 1,460 thumbnails)."""
        if self.adb_path is None:
            # Injected runner (tests): no process to kill.
            cancel.raise_if_cancelled()
            return self._runner(["-s", serial, *args] if serial else list(args), 24 * 3600)
        full = [str(self.adb_path), *(["-s", serial] if serial else []), *args]
        proc = subprocess.Popen(full, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                creationflags=_NO_WINDOW, encoding="utf-8", errors="replace")
        while True:
            try:
                out, err = proc.communicate(timeout=poll)  # keeps draining both pipes; no output is lost on retry
                break
            except subprocess.TimeoutExpired:
                if cancel.is_cancelled:
                    proc.kill()
                    proc.communicate()
                    cancel.raise_if_cancelled()
        return AdbResult(proc.returncode, out or "", err or "")
