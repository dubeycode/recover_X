"""Export of explicitly selected shared-storage folders with ``adb pull``.

Policy (enforced here, not just in the UI):
- Only paths strictly *below* the primary user's shared storage
  (``/sdcard``, ``/storage/emulated/0``, ``/storage/self/primary``).
- The storage root itself is refused: the operator must select folders.
- ``Android/data`` and ``Android/obb`` (app-specific areas) are refused, and so
  is their parent ``Android`` (``Android/media`` is allowed).
- Output goes to a new, uniquely named folder; nothing is overwritten.
- Every pulled file is hashed locally and recorded.

This exports files that currently exist. It cannot recover deleted files from
internal storage.
"""

from __future__ import annotations

import logging
import os
import posixpath
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from recoverx.adb.adb_client import AdbClient
from recoverx.core.errors import PathPolicyError
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.utils.hashing import sha256_file
from recoverx.utils.paths import create_unique_dir, is_within, unused_path

log = logging.getLogger(__name__)

SHARED_ROOTS = ("/sdcard", "/storage/emulated/0", "/storage/self/primary")
BLOCKED_SUBPATHS = ("android/data", "android/obb")


def normalize_shared_path(path: str) -> str:
    """Validate and normalize a remote path; raises ``PathPolicyError``."""
    if not isinstance(path, str) or not path.strip():
        raise PathPolicyError("Empty device path.")
    if any(ch in path for ch in ("\x00", "\n", "\r")):
        raise PathPolicyError("Device path contains control characters.")
    if not path.startswith("/"):
        raise PathPolicyError("Device path must be absolute.")
    norm = posixpath.normpath(path)
    for root in SHARED_ROOTS:
        if norm == root:
            raise PathPolicyError("Select specific folders; exporting the entire shared storage root is not allowed.")
        if norm.startswith(root + "/"):
            rel = norm[len(root) + 1 :]
            low = rel.casefold()
            if low == "android":
                raise PathPolicyError(
                    "The Android folder contains app-specific areas; select Android/media or its subfolders instead."
                )
            for blocked in BLOCKED_SUBPATHS:
                if low == blocked or low.startswith(blocked + "/"):
                    raise PathPolicyError(f"{norm} is an app-specific area and is not exported.")
            return norm
    raise PathPolicyError(f"{path} is outside user-accessible shared storage ({', '.join(SHARED_ROOTS)}).")


@dataclass
class PulledFile:
    remote_root: str
    local_path: Path
    size: int
    sha256: str


@dataclass
class PullResult:
    destination: Path
    files: list[PulledFile] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class SharedStorageExporter:
    def __init__(self, client: AdbClient) -> None:
        self.client = client

    def export(
        self,
        serial: str,
        remote_paths: list[str],
        dest_parent: Path,
        folder_name: str,
        *,
        progress: Callable[[str], None] | None = None,
        cancel: CancelToken = NEVER,
    ) -> PullResult:
        normalized = [normalize_shared_path(p) for p in remote_paths]  # validate all before doing anything
        if not normalized:
            raise PathPolicyError("No folders selected.")
        if not dest_parent.is_dir():
            raise PathPolicyError(f"Destination does not exist: {dest_parent}")
        dest = create_unique_dir(dest_parent, folder_name)
        result = PullResult(dest)
        for remote in normalized:
            cancel.raise_if_cancelled()
            # adb copies a folder *into* an existing local folder (giving DCIM/DCIM), but *as* a local
            # folder that does not exist yet. So pick a name that is still free and let adb create it.
            target = unused_path(dest, posixpath.basename(remote))
            if progress:
                progress(f"Pulling {remote} ...")
            res = self.client.run_cancellable(["pull", "-a", remote, str(target)], serial=serial, cancel=cancel)
            if res.returncode != 0:
                result.errors.append(f"{remote}: {(res.stderr or res.stdout).strip()[:500]}")
                if os.name == "nt" and re.search(r"too long|cannot create|No such file", res.stderr or ""):
                    result.errors.append(f"{remote}: some files may be missing because their path on this computer "
                                         "would be too long. Export again to a short folder such as D:\\Recovered.")
            target.mkdir(exist_ok=True)  # an empty or failed pull still gets its folder
            for f in sorted(target.rglob("*")):
                cancel.raise_if_cancelled()
                if f.is_file() and not f.is_symlink() and is_within(f, dest):
                    result.files.append(PulledFile(remote, f, f.stat().st_size, sha256_file(f, cancel=cancel)))
            if progress:
                progress(f"{remote}: {sum(1 for x in result.files if x.remote_root == remote)} file(s) exported")
        log.info("adb export finished", extra={"fields": {"files": len(result.files), "errors": len(result.errors)}})
        return result
