"""Background task runner: keeps scans, hashing and ADB calls off the UI thread."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from recoverx.core.errors import OperationCancelled, RecoverXError
from recoverx.utils.cancel import CancelToken

log = logging.getLogger(__name__)

TaskFn = Callable[[Callable[[Any], None], CancelToken], Any]


class _Signals(QObject):
    progress = Signal(object)
    result = Signal(object)
    error = Signal(str)
    cancelled = Signal()
    done = Signal()


class Task(QRunnable):
    def __init__(self, fn: TaskFn) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.fn = fn
        self.signals = _Signals()
        self.cancel_token = CancelToken()

    def cancel(self) -> None:
        self.cancel_token.cancel()

    def run(self) -> None:
        try:
            result = self.fn(self.signals.progress.emit, self.cancel_token)
        except OperationCancelled:
            self.signals.cancelled.emit()
        except RecoverXError as exc:
            self.signals.error.emit(str(exc))
        except Exception as exc:  # surface, never crash the UI
            log.exception("background task failed")
            self.signals.error.emit(f"Unexpected error: {exc}")
        else:
            self.signals.result.emit(result)
        finally:
            self.signals.done.emit()


_active: set[Task] = set()


def start_task(
    fn: TaskFn,
    *,
    on_result: Callable[[Any], None] | None = None,
    on_error: Callable[[str], None] | None = None,
    on_progress: Callable[[Any], None] | None = None,
    on_cancelled: Callable[[], None] | None = None,
    on_done: Callable[[], None] | None = None,
) -> Task:
    task = Task(fn)
    s = task.signals
    if on_result:
        s.result.connect(on_result)
    if on_error:
        s.error.connect(on_error)
    if on_progress:
        s.progress.connect(on_progress)
    if on_cancelled:
        s.cancelled.connect(on_cancelled)
    if on_done:
        s.done.connect(on_done)
    s.done.connect(lambda: _active.discard(task))
    _active.add(task)
    QThreadPool.globalInstance().start(task)
    return task


def cancel_all_and_wait(timeout_ms: int = 5000) -> None:
    for t in list(_active):
        t.cancel()
    QThreadPool.globalInstance().waitForDone(timeout_ms)
