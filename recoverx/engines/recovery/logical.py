"""Logical File Discovery Engine for disk images.

Lists the files a filesystem currently shows - what a file explorer would see -
by parsing the image's own metadata (never ``os.walk`` on a mounted drive).

These are **existing** files. They are never recovery candidates and never get
a "deleted" or "recovered" label. The engine exists so that:

- the operator can see what the source still contains;
- tests and the proof of concept can show that a deleted file is no longer
  visible to normal enumeration while its content is still recoverable.

The Android equivalents (``recoverx.adb``: shared-storage export, recently
deleted trash, hidden/cache files) are logical discovery too: they read files
the phone still holds through ADB, not raw storage.
"""

from __future__ import annotations

from dataclasses import dataclass

from recoverx.engines.filesystem.common import read_entries
from recoverx.engines.filesystem.volumes import SourceLayout


@dataclass(frozen=True)
class ExistingFile:
    path: str
    size: int
    filesystem: str
    extents: tuple[tuple[int, int], ...]


def list_existing_files(layout: SourceLayout) -> list[ExistingFile]:
    out: list[ExistingFile] = []
    for vol in layout.volumes:
        for e in read_entries(vol, vol.notes.append):
            if not e.deleted and not e.is_dir:
                out.append(ExistingFile(e.full_path, e.size, vol.kind, tuple(e.extents)))
    return out
