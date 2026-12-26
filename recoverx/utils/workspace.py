"""Temporary working folders: copies RecoverX needs to show a preview, before the user decides to save anything.

They live in ``<data_dir>/temp`` and are deleted when they are no longer shown, when RecoverX closes, and (after a
crash) at the next start. A folder that another running RecoverX still uses is left alone.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import time
from pathlib import Path

log = logging.getLogger(__name__)

PREFIX = "search_"
_LOCK = "in_use.lock"
_STALE_SECONDS = 24 * 3600


class TempWorkspace:
    """One temporary folder. ``path`` holds the copies until ``discard`` is called."""

    def __init__(self, root: Path) -> None:
        root.mkdir(parents=True, exist_ok=True)
        self.path = Path(tempfile.mkdtemp(prefix=PREFIX, dir=root))
        self._lock = open(self.path / _LOCK, "wb")  # noqa: SIM115 - held open: marks the folder as in use

    def discard(self) -> None:
        self._lock.close()
        shutil.rmtree(self.path, ignore_errors=True)  # a file open in a viewer is removed at the next start
        if self.path.exists():
            log.warning("temporary folder not completely removed; retried at the next start")


def remove_leftovers(root: Path) -> int:
    """Delete working folders left by a crash. Returns how many were removed."""
    removed = 0
    if not root.is_dir():
        return removed
    for folder in root.glob(PREFIX + "*"):
        if folder.is_symlink() or not folder.is_dir():
            continue
        try:
            if os.name != "nt" and time.time() - folder.stat().st_mtime < _STALE_SECONDS:
                continue  # an open file does not block deletion here, so only old folders are safe to remove
            (folder / _LOCK).unlink(missing_ok=True)  # Windows refuses while another RecoverX holds it open
        except OSError:
            continue
        shutil.rmtree(folder, ignore_errors=True)
        removed += not folder.exists()
    return removed
