"""Thread-safe cancellation token shared between the UI thread and workers."""

from __future__ import annotations

import threading

from recoverx.core.errors import OperationCancelled


class CancelToken:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise OperationCancelled("Operation cancelled by operator")


#: A token that is never cancelled, for callers that do not need cancellation.
NEVER = CancelToken()
