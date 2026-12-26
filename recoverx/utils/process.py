"""Identity of a process: its number plus its start time, because Windows reuses numbers quickly."""

from __future__ import annotations

import os
import sys
from functools import lru_cache


def _start_time(pid: int) -> int | None:
    """Start time of a running process in the system's own unit, or None when it does not run (any more)."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.OpenProcess(0x1000 | 0x00100000, False, pid)  # query limited information, synchronize
        if not handle:
            return None
        try:
            if k32.WaitForSingleObject(handle, 0) == 0:  # ended, but somebody still holds a handle
                return None
            created, ended, kernel, user = (wintypes.FILETIME() for _ in range(4))
            if not k32.GetProcessTimes(handle, *(ctypes.byref(t) for t in (created, ended, kernel, user))):
                return None
            return created.dwHighDateTime << 32 | created.dwLowDateTime
        finally:
            k32.CloseHandle(handle)
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            return int(fh.read().rsplit(b")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except OSError:
        pass
    return 0  # runs, start time unknown


@lru_cache(maxsize=1)
def own_identity() -> str:
    return f"{os.getpid()}:{_start_time(os.getpid())}"


def is_running(identity: str | None) -> bool:
    """Does the process with this identity still run?"""
    try:
        pid, started = (identity or "").split(":")
        return str(_start_time(int(pid))) == started
    except (ValueError, OverflowError):
        return False
