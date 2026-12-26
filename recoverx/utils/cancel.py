"""Thread-safe token to cancel, pause and resume a worker, shared between the UI thread and the worker.

Workers call ``raise_if_cancelled()`` often. That is the only place where a worker stops or waits, so a pause always
happens between two complete steps.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from recoverx.core.errors import OperationCancelled


class CancelToken:
    def __init__(self) -> None:
        self._cancelled = threading.Event()
        self._running = threading.Event()
        self._running.set()
        #: called in the worker's thread with True when it starts waiting and False when it goes on
        self.on_pause: Callable[[bool], None] | None = None

    def cancel(self) -> None:
        self._cancelled.set()
        self._running.set()  # a paused worker must wake up to stop

    def pause(self) -> None:
        if not self._cancelled.is_set():
            self._running.clear()

    def resume(self) -> None:
        self._running.set()

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()

    @property
    def is_paused(self) -> bool:
        return not self._running.is_set()

    def raise_if_cancelled(self) -> None:
        if not self._running.is_set():
            if self.on_pause:
                self.on_pause(True)
            self._running.wait()
            if self.on_pause and not self._cancelled.is_set():
                self.on_pause(False)
        if self._cancelled.is_set():
            raise OperationCancelled("Operation cancelled by operator")


class _Never(CancelToken):
    """The shared default token. Cancelling or pausing it would affect unrelated work, so it refuses."""

    def cancel(self) -> None:
        raise RuntimeError("NEVER cannot be cancelled; pass a CancelToken of your own")

    pause = cancel


#: A token that is never cancelled, for callers that do not need cancellation.
NEVER: CancelToken = _Never()
