"""Loader for the optional native modules (``native/``, built with ``python -m tools.build_native``).

The application works without them. Every function here returns ``None`` when the module is missing, was refused by
the operating system, or has another interface version; the caller then uses its Python way or says that something was
not checked. Set ``RECOVERX_NO_NATIVE=1`` to ignore the modules.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

log = logging.getLogger(__name__)

MEDIA_ABI = 1  # RX_MEDIA_ABI in native/cpp/include/rx_media.h
_INTACT, _DAMAGED = 0, 1


@dataclass(frozen=True)
class JpegReport:
    intact: bool
    detail: str


class _RxJpegReport(ctypes.Structure):  # rx_jpeg_report
    _fields_ = [
        ("verdict", ctypes.c_int32), ("width", ctypes.c_uint32), ("height", ctypes.c_uint32),
        ("progressive", ctypes.c_int32), ("offset", ctypes.c_uint64), ("units_ok", ctypes.c_uint64),
        ("units", ctypes.c_uint64), ("message", ctypes.c_char * 160),
    ]


def library_path(name: str) -> Path:
    suffix = {"win32": ".dll", "darwin": ".dylib"}.get(sys.platform, ".so")
    return Path(__file__).resolve().parent / "bin" / f"{name}{suffix}"


@lru_cache(maxsize=1)
def _media() -> tuple[ctypes.CDLL | None, str]:
    """The media library, or None and the reason."""
    if os.environ.get("RECOVERX_NO_NATIVE"):
        return None, "switched off (RECOVERX_NO_NATIVE)"
    path = library_path("rx_media")
    if not path.is_file():
        return None, "not built"
    try:
        lib = ctypes.CDLL(str(path))
        lib.rx_media_abi.restype = ctypes.c_uint32
        abi = lib.rx_media_abi()
        if abi != MEDIA_ABI:
            return None, f"interface version {abi}, this version of RecoverX needs {MEDIA_ABI}"
        lib.rx_check_jpeg.restype = ctypes.c_int32
        lib.rx_check_jpeg.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_int32),
                                      ctypes.POINTER(_RxJpegReport)]
    except (OSError, AttributeError) as exc:  # refused by Windows, wrong architecture, or not our library
        log.warning("native media module not usable: %s", exc)
        return None, str(exc)
    return lib, ""


def media_status() -> str:
    """One line for the About page and diagnostics."""
    lib, reason = _media()
    return "active" if lib is not None else f"not active: {reason}"


def check_jpeg(data: bytes) -> JpegReport | None:
    lib, _reason = _media()
    if lib is None:
        return None
    report = _RxJpegReport()
    verdict = lib.rx_check_jpeg(data, len(data), None, ctypes.byref(report))
    if verdict not in (_INTACT, _DAMAGED):
        return None  # rare JPEG variant or above the limit: not a statement about the data
    text = report.message.decode("ascii", "replace")
    if verdict == _DAMAGED:
        text += f" (at byte {report.offset}"
        text += f", after {report.units_ok} of {report.units} picture blocks)" if report.units else ")"
    return JpegReport(verdict == _INTACT, text)
