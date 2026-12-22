"""Exception hierarchy. UI code catches ``RecoverXError`` and shows its message."""

from __future__ import annotations


class RecoverXError(Exception):
    """Base class for expected, user-explainable failures."""


class OperationCancelled(RecoverXError):
    """Raised inside a worker when the operator cancels the operation."""


class AuthorizationError(RecoverXError):
    """The case has no recorded authorization for the requested action."""


class SourceError(RecoverXError):
    """A source cannot be opened, or changed since it was registered."""


class ExportError(RecoverXError):
    """An export destination or write was refused or failed."""


class AdbError(RecoverXError):
    """ADB is unavailable or a command failed."""


class AdbNotFoundError(AdbError):
    """No adb executable could be located."""


class PathPolicyError(RecoverXError):
    """A path violates the safety policy (traversal, restricted area, ...)."""
