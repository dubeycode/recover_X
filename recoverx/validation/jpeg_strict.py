"""Strict JPEG check: is the coded picture data itself undamaged?

Image decoders are built to show something whatever happens. When part of a photo was overwritten they paint grey or
shifted blocks and report success, so "it decodes" does not mean "it is complete". libjpeg-turbo does notice the
contradiction - it counts it as a *warning* - but Pillow does not pass warnings on. Two ways to get at the answer:

1. the optional C++ module (``native/cpp``), which decodes every coefficient and accepts no contradiction at all;
2. Qt's JPEG reader, part of the application anyway, which reports libjpeg-turbo's warnings as Qt messages.

When neither is available the answer is ``None``: not checked. It is never assumed to be fine.

"Intact" is strong evidence, not proof, because JPEG has no checksum. Measured with
``python -m tools.measure_damage_detection`` for way 2: zeros or random bytes in a photo are practically always
noticed, but about 1 in 9 baseline photos (28 of 240) with a piece of *another photo's* data inside is not - the foreign codes are
valid and happen to fill the same number of blocks. A JPEG is therefore never called complete.
"""

from __future__ import annotations

import atexit
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from recoverx import native

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class StrictResult:
    intact: bool
    detail: str
    checker: str


def check_jpeg(data: bytes) -> StrictResult | None:
    """Verdict on a complete JPEG file, or None when it could not be checked."""
    report = native.check_jpeg(data)
    if report is not None:
        return StrictResult(report.intact, report.detail, "strict entropy decode")
    return _check_with_qt(data)


# ------------------------------------------------------------------------------------------------ Qt / libjpeg-turbo
_captured: dict[int, list[str]] = {}  # thread id -> messages of the check that thread is running
_install_lock = threading.Lock()
_previous: Callable | None = None
_installed = False


def _on_message(kind, context, text: str) -> None:
    messages = _captured.get(threading.get_ident())
    if messages is not None:
        messages.append(text)
    elif _previous is not None:
        _previous(kind, context, text)
    else:
        log.info("Qt: %s", text)


def _install() -> None:
    """Listen to Qt's messages. They are global, so messages of other threads are passed on unchanged."""
    global _installed, _previous
    from PySide6.QtCore import qInstallMessageHandler

    with _install_lock:
        if not _installed:
            _previous = qInstallMessageHandler(_on_message)
            atexit.register(qInstallMessageHandler, None)
            _installed = True


def _check_with_qt(data: bytes) -> StrictResult | None:
    try:
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize
        from PySide6.QtGui import QImageReader
    except ImportError:
        return None
    _install()
    raw = QByteArray(data)
    buffer = QBuffer(raw)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer, b"jpeg")
    size = reader.size()
    if not size.isValid():
        return None
    # All coded data is read whatever the output size; a small output only saves time and memory.
    reader.setScaledSize(QSize(max(1, size.width() // 8), max(1, size.height() // 8)))
    me = threading.get_ident()
    _captured[me] = messages = []
    try:
        image = reader.read()
    finally:
        del _captured[me]
    if messages:
        return StrictResult(False, messages[0].strip().rstrip("."), "libjpeg-turbo warnings")
    if image.isNull():
        return None  # refused for another reason (for example a memory limit): not a statement about the data
    return StrictResult(True, "no contradiction in the coded data", "libjpeg-turbo warnings")
