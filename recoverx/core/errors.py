"""Exception hierarchy. UI code catches ``RecoverXError`` and shows its message.

Every error has a stable ``code`` (docs/19-api-contracts.md) for logs, reports and support, says whether trying again
can help, and can carry advice for the operator and technical details for the log.
"""

from __future__ import annotations


class RecoverXError(Exception):
    """Base class for expected, user-explainable failures."""

    code = "RECOVERX_ERROR"
    retryable = False
    advice = ""

    def __init__(self, message: str = "", *, details: str = "", advice: str | None = None,
                 session_id: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details
        self.session_id = session_id
        if advice is not None:
            self.advice = advice

    def as_dict(self) -> dict[str, object]:
        return {"code": self.code, "message": self.message, "details": self.details, "retryable": self.retryable,
                "advice": self.advice, "session_id": self.session_id}


class OperationCancelled(RecoverXError):
    """Raised inside a worker when the operator cancels the operation."""

    code = "RECOVERY_CANCELLED"
    retryable = True


class AuthorizationError(RecoverXError):
    """The case has no recorded authorization for the requested action."""

    code = "NOT_AUTHORIZED"


class SourceError(RecoverXError):
    """A source cannot be opened or read."""

    code = "SOURCE_NOT_READABLE"
    retryable = True


class SourceChangedError(SourceError):
    """The content of a source is no longer what was registered."""

    code = "SOURCE_CHANGED"
    retryable = False
    advice = "Add the image again as a new source, so that results belong to exactly one version of it."


class SessionError(RecoverXError):
    """A scan cannot be continued."""

    code = "SESSION_NOT_RESUMABLE"
    advice = "Start a new scan. The results found so far stay available."


class ExportError(RecoverXError):
    """An export destination or write was refused or failed."""

    code = "EXPORT_FAILED"
    retryable = True


class AdbError(RecoverXError):
    """ADB is unavailable or a command failed."""

    code = "DEVICE_ERROR"
    retryable = True


class DeviceDisconnectedError(AdbError):
    """The phone went away during an operation."""

    code = "DEVICE_DISCONNECTED"
    advice = "Check the cable, unlock the phone and start again."


class AdbNotFoundError(AdbError):
    """No adb executable could be located."""

    code = "ADB_NOT_FOUND"
    retryable = False


class PathPolicyError(RecoverXError):
    """A path violates the safety policy (traversal, restricted area, ...)."""

    code = "PATH_REFUSED"


class InsufficientStorageError(PathPolicyError):
    """The destination has not enough free space."""

    code = "INSUFFICIENT_STORAGE"
    retryable = True
