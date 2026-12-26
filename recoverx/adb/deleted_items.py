"""Recently deleted items that still exist in shared storage, found and copied over standard ADB.

What still exists on a non-rooted phone:

- **Android trash** (Android 11+). When an app deletes media through MediaStore's trash (Files by Google,
  Google Photos, many gallery and file-manager apps), Android does not erase the file at once. It renames it to
  ``.trashed-<expiry>-<original name>`` in the same folder and erases it after ``<expiry>`` (Unix seconds,
  normally 30 days after deletion).
- **App recycle bins** kept in shared storage, for example WhatsApp ``.trash``, MIUI Gallery ``.trashBin``,
  Samsung Gallery ``Android/.Trash``, Huawei Gallery ``Pictures/.Gallery2/recycle``.

What does not exist: files deleted permanently (trash emptied, expired, or deleted without a trash). On modern
Android their storage is encrypted with per-file keys that are discarded on deletion and the blocks are TRIMmed,
so no method over standard ADB can read them.

The phone is only read: files are copied with ``adb pull``; nothing is restored, renamed or deleted on the device.
"""

from __future__ import annotations

import logging
import posixpath
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from recoverx.adb.adb_client import AdbClient
from recoverx.adb.shared_storage_export import SHARED_ROOTS, normalize_shared_path
from recoverx.core.errors import AdbError, OperationCancelled, PathPolicyError
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.utils.hashing import sha256_file
from recoverx.utils.paths import (
    create_unique_dir, open_new_file, require_space, safe_component, safe_subdir,
)

log = logging.getLogger(__name__)

_TRASHED = re.compile(r"^\.trashed-(\d{1,12})-(.+)$", re.DOTALL)
_DONE = "__RECOVERX_SEARCH_DONE__"

#: One remote command built from fixed strings only. Android/data and Android/obb are pruned (app-private).
#: ``stat`` prints size|mtime|path for every candidate; the marker proves the search ran to the end.
SEARCH_COMMAND = (
    "find /sdcard/ \\( -path /sdcard/Android/data -o -path /sdcard/Android/obb \\) -prune -o -type f "
    "\\( -name '.trashed-*' -o -ipath '*trash*' -o -ipath '*recycle*' \\) "
    "-exec stat -c '%s|%Y|%n' {} + 2>/dev/null; echo " + _DONE
)

# Folder names that are recycle bins. Hidden folders (".trash", ".trashBin", ".RecycleBin", ".FileManagerRecycler")
# match by word; these plain names match exactly; "recycle" counts only inside a hidden app folder
# (".Gallery2/recycle", ".estrongs/recycle").
_BIN_WORDS = ("trash", "recycle")
_BIN_NAMES = {"recyclebin", "recycle bin", "recycle_bin", "recycler"}
_MARKER_FILES = {".nomedia"}


class DeletedSource(str, Enum):
    ANDROID_TRASH = "android_trash"
    APP_RECYCLE_BIN = "app_recycle_bin"

    @property
    def label(self) -> str:
        return {"android_trash": "Android trash", "app_recycle_bin": "App recycle bin"}[self.value]


@dataclass(frozen=True)
class DeletedItem:
    remote_path: str
    size: int
    modified: int  # Unix seconds: last modification of the file on the phone
    source: DeletedSource
    original_name: str
    erase_after: int | None = None  # Unix seconds; Android trash only

    @property
    def folder(self) -> str:
        """Folder on the phone, relative to shared storage (e.g. ``Download/Invoices``)."""
        return _relative(posixpath.dirname(self.remote_path))


def _relative(norm: str) -> str:
    for root in SHARED_ROOTS:
        if norm == root:
            return ""
        if norm.startswith(root + "/"):
            return norm[len(root) + 1:]
    return norm


def _in_recycle_bin(folders: list[str]) -> bool:
    for i, seg in enumerate(folders):
        s = seg.casefold()
        if s.startswith(".") and any(w in s for w in _BIN_WORDS):
            return True
        if s in _BIN_NAMES:
            return True
        if s == "recycle" and i > 0 and folders[i - 1].startswith("."):
            return True
    return False


def classify(remote_path: str, size: int, modified: int) -> DeletedItem | None:
    """Return a ``DeletedItem`` if the file is in Android's trash or an app recycle bin, else ``None``."""
    try:
        norm = normalize_shared_path(remote_path)
    except PathPolicyError:
        return None
    parts = _relative(norm).split("/")
    name, folders = parts[-1], parts[:-1]
    if name.casefold() in _MARKER_FILES:
        return None
    m = _TRASHED.match(name)
    if m:
        return DeletedItem(norm, size, modified, DeletedSource.ANDROID_TRASH, m.group(2), int(m.group(1)))
    if _in_recycle_bin(folders):
        return DeletedItem(norm, size, modified, DeletedSource.APP_RECYCLE_BIN, name)
    return None


def parse_listing(text: str) -> list[DeletedItem]:
    """Parse ``size|mtime|path`` lines from ``SEARCH_COMMAND``; unrelated or malformed lines are ignored."""
    items: dict[str, DeletedItem] = {}
    for line in text.splitlines():
        parts = line.rstrip("\r").split("|", 2)
        if len(parts) != 3 or not parts[0].isdigit() or not parts[1].lstrip("-").isdigit():
            continue
        it = classify(parts[2], int(parts[0]), int(parts[1]))
        if it is not None:
            items.setdefault(it.remote_path, it)
    return sorted(items.values(), key=lambda i: (i.source.value, i.folder.casefold(), i.original_name.casefold()))


@dataclass
class RestoredFile:
    item: DeletedItem
    local_path: Path
    size: int
    sha256: str


@dataclass
class DeletedExportResult:
    destination: Path
    files: list[RestoredFile] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class DeletedItemFinder:
    def __init__(self, client: AdbClient) -> None:
        self.client = client

    def scan(self, serial: str, *, timeout: float = 300.0) -> list[DeletedItem]:
        # find exits non-zero when some folders are unreadable; the marker, not the exit code, proves completion.
        out = self.client.run(["shell", SEARCH_COMMAND], serial=serial, timeout=timeout, check=False)
        if _DONE not in out:
            raise AdbError("The search on the phone did not finish. Reconnect the phone, unlock it and try again.")
        items = parse_listing(out)
        log.info("deleted-item search finished", extra={"fields": {"items": len(items)}})
        return items

    def export(
        self,
        serial: str,
        items: list[DeletedItem],
        dest_parent: Path,
        folder_name: str,
        *,
        progress: Callable[[str], None] | None = None,
        cancel: CancelToken = NEVER,
    ) -> DeletedExportResult:
        """Copy each item to ``<dest>/<source>/<phone folder>/<original name>``; never overwrites."""
        if not items:
            raise PathPolicyError("No items selected.")
        for it in items:  # validate everything before copying anything
            if normalize_shared_path(it.remote_path) != it.remote_path:
                raise PathPolicyError(f"{it.remote_path} is not a normalized shared-storage path.")
        if not dest_parent.is_dir():
            raise PathPolicyError(f"Destination does not exist: {dest_parent}")
        require_space(dest_parent, sum(it.size for it in items))
        dest = create_unique_dir(dest_parent, folder_name)
        result = DeletedExportResult(dest)
        for n, it in enumerate(items, 1):
            cancel.raise_if_cancelled()
            local_dir = safe_subdir(dest / safe_component(it.source.value), it.folder.split("/"))
            local_dir.mkdir(parents=True, exist_ok=True)
            path, fh = open_new_file(local_dir, it.original_name)  # reserves a free name; never overwrites
            fh.close()
            if progress:
                progress(f"[{n}/{len(items)}] {it.folder}/{it.original_name}")
            try:
                res = self.client.run_cancellable(["pull", "-a", it.remote_path, str(path)], serial=serial, cancel=cancel)
            except (OperationCancelled, AdbError):
                path.unlink(missing_ok=True)  # never leave a half-copied file behind
                raise
            if res.returncode != 0 or not path.is_file():
                path.unlink(missing_ok=True)
                result.errors.append(f"{it.remote_path}: {(res.stderr or res.stdout).strip()[:300] or 'copy failed'}")
                continue
            size = path.stat().st_size
            if size != it.size:
                result.errors.append(f"{it.remote_path}: size changed on the phone since the search "
                                     f"({it.size} -> {size} bytes); the copy is the current version.")
            result.files.append(RestoredFile(it, path, size, sha256_file(path, cancel=cancel)))
        log.info("deleted-item export finished", extra={"fields": {"files": len(result.files), "errors": len(result.errors)}})
        return result
