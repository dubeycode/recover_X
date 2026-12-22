"""Photo previews from thumbnail and image caches in shared storage, over standard ADB (no root).

Why this works: Android's media scanner and many gallery and messaging apps keep small preview copies of photos in
hidden cache files. These caches are not always cleaned when the photo itself is deleted, so they can still show
photos that are gone. This is the "basic scan" that phone-recovery tools perform without root.

Where previews live in shared storage:

- ``.thumbdata*`` files in ``DCIM/.thumbnails`` (Android 9 and older): one file holding many JPEG thumbnails back to
  back.
- ``.thumbnails`` folders (Android 10+ keeps one in DCIM, Pictures, Movies…; gallery apps keep their own): one small
  JPEG per photo or video.
- Hidden image caches of apps (folders such as ``.cache`` or ``.imagecache``) in shared storage.

Honest limits: previews are small (typically 100–500 pixels on the long side), so the full-size photo cannot be
rebuilt from them; some previews show photos that still exist; caches in app-private storage (``Android/data``,
``/data``) are not read.

The phone is only read: cache files are copied with ``adb pull`` and previews are extracted from the copies on this
computer with the signature carver. Nothing on the device is changed.
"""

from __future__ import annotations

import io
import logging
import posixpath
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from PIL import Image

from recoverx.adb.adb_client import AdbClient
from recoverx.adb.deleted_items import _relative
from recoverx.adb.shared_storage_export import normalize_shared_path
from recoverx.core.errors import AdbError, OperationCancelled, PathPolicyError
from recoverx.engines.carving.carver import CarvedCandidate, CarveSettings, SignatureCarver
from recoverx.engines.carving.types import FileType
from recoverx.sources.disk_image import DiskImageSource
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.utils.hashing import sha256_file
from recoverx.utils.paths import create_unique_dir, open_new_file, safe_component
from recoverx.validation.status import ValidationStatus

log = logging.getLogger(__name__)

_DONE = "__RECOVERX_CACHE_SEARCH_DONE__"

#: One remote command built from fixed strings only; Android/data and Android/obb are pruned (app-private).
#: The patterns are broad on purpose; ``classify_cache`` decides what is really a cache.
CACHE_SEARCH_COMMAND = (
    "find /sdcard/ \\( -path /sdcard/Android/data -o -path /sdcard/Android/obb \\) -prune -o -type f "
    "\\( -ipath '*thumb*' -o -ipath '*/.*cache*' \\) "
    "-exec stat -c '%s|%Y|%n' {} + 2>/dev/null; echo " + _DONE
)

MAX_CACHE_FILE = 1 << 30  # larger "cache" files are almost certainly not image caches (or a video cache)
MIN_PREVIEW_SIDE = 40  # smaller images are app icons and UI sprites, not photo previews
PREVIEW_STATUSES = (ValidationStatus.VALIDATED, ValidationStatus.PARTIALLY_VALID)


class CacheKind(str, Enum):
    THUMBDATA = "thumbdata"
    THUMBNAILS = "thumbnails"
    APP_CACHE = "app_cache"

    @property
    def label(self) -> str:
        return {"thumbdata": "Thumbnail database", "thumbnails": "Thumbnail folder",
                "app_cache": "App image cache"}[self.value]


@dataclass(frozen=True)
class CacheFile:
    remote_path: str
    size: int
    modified: int  # Unix seconds
    kind: CacheKind

    @property
    def name(self) -> str:
        return posixpath.basename(self.remote_path)

    @property
    def folder(self) -> str:
        return _relative(posixpath.dirname(self.remote_path))


def classify_cache(remote_path: str, size: int, modified: int) -> CacheFile | None:
    """Return a ``CacheFile`` when the path is a thumbnail database, a file in a hidden thumbnail folder, or a file in
    a hidden app cache folder in shared storage; otherwise ``None``."""
    if size <= 0 or size > MAX_CACHE_FILE:
        return None
    try:
        norm = normalize_shared_path(remote_path)
    except PathPolicyError:
        return None
    parts = _relative(norm).split("/")
    name, folders = parts[-1], [f.casefold() for f in parts[:-1]]
    low = name.casefold()
    if low == ".nomedia" or low.startswith(".trashed-"):
        return None
    if low.startswith(".thumbdata"):
        return CacheFile(norm, size, modified, CacheKind.THUMBDATA)
    if any(f.startswith(".") and "thumb" in f for f in folders):
        return CacheFile(norm, size, modified, CacheKind.THUMBNAILS)
    if any(f.startswith(".") and "cache" in f for f in folders):
        return CacheFile(norm, size, modified, CacheKind.APP_CACHE)
    return None


def parse_cache_listing(text: str) -> list[CacheFile]:
    """Parse ``size|mtime|path`` lines; unrelated or malformed lines are ignored."""
    found: dict[str, CacheFile] = {}
    for line in text.splitlines():
        parts = line.rstrip("\r").split("|", 2)
        if len(parts) != 3 or not parts[0].isdigit() or not parts[1].lstrip("-").isdigit():
            continue
        cf = classify_cache(parts[2], int(parts[0]), int(parts[1]))
        if cf is not None:
            found.setdefault(cf.remote_path, cf)
    order = {CacheKind.THUMBDATA: 0, CacheKind.THUMBNAILS: 1, CacheKind.APP_CACHE: 2}
    return sorted(found.values(), key=lambda c: (order[c.kind], c.folder.casefold(), c.name.casefold()))


@dataclass
class CopiedCache:
    cache: CacheFile
    local_path: Path
    size: int
    sha256: str


@dataclass
class Preview:
    cache: CacheFile
    local_path: Path
    offset: int  # where the image starts inside the cache file
    size: int
    file_type: FileType
    status: ValidationStatus
    width: int
    height: int
    sha256: str


@dataclass
class PreviewResult:
    destination: Path
    copied: list[CopiedCache] = field(default_factory=list)
    previews: list[Preview] = field(default_factory=list)
    duplicates: int = 0  # identical images already extracted (the same preview kept by two caches)
    too_small: int = 0  # icons and UI images below MIN_PREVIEW_SIDE
    damaged: int = 0  # image signatures whose data is corrupted or incomplete
    errors: list[str] = field(default_factory=list)

    @property
    def previews_dir(self) -> Path:
        return self.destination / "previews"


def _image_size(data: bytes) -> tuple[int, int] | None:
    try:
        with Image.open(io.BytesIO(data)) as img:
            return img.size
    except Exception:  # noqa: BLE001 - any decoder failure means "not a usable preview"
        return None


class ThumbnailCacheScanner:
    def __init__(self, client: AdbClient) -> None:
        self.client = client

    def scan(self, serial: str, *, timeout: float = 300.0) -> list[CacheFile]:
        out = self.client.run(["shell", CACHE_SEARCH_COMMAND], serial=serial, timeout=timeout, check=False)
        if _DONE not in out:
            raise AdbError("The search on the phone did not finish. Reconnect the phone, unlock it and try again.")
        files = parse_cache_listing(out)
        log.info("cache search finished", extra={"fields": {"files": len(files)}})
        return files

    def extract(
        self,
        serial: str,
        files: list[CacheFile],
        dest_parent: Path,
        folder_name: str,
        *,
        progress: Callable[[str], None] | None = None,
        cancel: CancelToken = NEVER,
    ) -> PreviewResult:
        """Copy each cache file to ``<dest>/cache_files/...`` and extract the images it holds to
        ``<dest>/previews/<phone folder>/``. Never overwrites; the phone is only read."""
        if not files:
            raise PathPolicyError("No cache files selected.")
        for cf in files:  # validate everything before copying anything
            if normalize_shared_path(cf.remote_path) != cf.remote_path:
                raise PathPolicyError(f"{cf.remote_path} is not a normalized shared-storage path.")
        if not dest_parent.is_dir():
            raise PathPolicyError(f"Destination does not exist: {dest_parent}")
        dest = create_unique_dir(dest_parent, folder_name)
        result = PreviewResult(dest)
        seen: set[str] = set()
        carver = SignatureCarver(CarveSettings(file_types=(FileType.JPEG, FileType.PNG)))
        for n, cf in enumerate(files, 1):
            cancel.raise_if_cancelled()
            if progress:
                progress(f"[{n}/{len(files)}] {cf.folder}/{cf.name}")
            copied = self._pull(serial, cf, dest / "cache_files", result, cancel)
            if copied is None:
                continue
            result.copied.append(copied)
            self._carve(copied, result, seen, carver, cancel)
        log.info("cache previews extracted", extra={"fields": {
            "cache_files": len(result.copied), "previews": len(result.previews), "duplicates": result.duplicates,
            "errors": len(result.errors)}})
        return result

    def _pull(self, serial: str, cf: CacheFile, root: Path, result: PreviewResult,
              cancel: CancelToken) -> CopiedCache | None:
        local_dir = root
        for seg in cf.folder.split("/") if cf.folder else []:
            local_dir = local_dir / safe_component(seg)
        local_dir.mkdir(parents=True, exist_ok=True)
        path, fh = open_new_file(local_dir, cf.name)  # reserves a free name; never overwrites
        fh.close()
        try:
            res = self.client.run_cancellable(["pull", "-a", cf.remote_path, str(path)], serial=serial, cancel=cancel)
        except (OperationCancelled, AdbError):
            path.unlink(missing_ok=True)
            raise
        if res.returncode != 0 or not path.is_file():
            path.unlink(missing_ok=True)
            result.errors.append(f"{cf.remote_path}: {(res.stderr or res.stdout).strip()[:300] or 'copy failed'}")
            return None
        return CopiedCache(cf, path, path.stat().st_size, sha256_file(path, cancel=cancel))

    def _carve(self, copied: CopiedCache, result: PreviewResult, seen: set[str], carver: SignatureCarver,
               cancel: CancelToken) -> None:
        cf = copied.cache
        out_dir = result.previews_dir
        for seg in cf.folder.split("/") if cf.folder else []:
            out_dir = out_dir / safe_component(seg)
        found: list[CarvedCandidate] = []
        try:
            with DiskImageSource(copied.local_path) as src:
                carver.carve(src, found.append, cancel=cancel)
                for cand in found:
                    if cand.validation.status not in PREVIEW_STATUSES:
                        result.damaged += 1
                        continue
                    if cand.sha256 in seen:
                        result.duplicates += 1
                        continue
                    data = src.read_at(cand.offset, cand.length)
                    dims = _image_size(data)
                    if dims is None or min(dims) < MIN_PREVIEW_SIDE:
                        result.too_small += 1
                        continue
                    seen.add(cand.sha256)
                    out_dir.mkdir(parents=True, exist_ok=True)
                    stem = cf.name.lstrip(".").rsplit(".", 1)[0] or "preview"
                    name = f"{stem}_{cand.offset:08X}.{cand.file_type.extension}"
                    path, fh = open_new_file(out_dir, name)
                    with fh:
                        fh.write(data)
                    result.previews.append(Preview(cf, path, cand.offset, cand.length, cand.file_type,
                                                   cand.validation.status, dims[0], dims[1], cand.sha256))
        except OperationCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - one unreadable cache must not stop the others
            result.errors.append(f"{cf.remote_path}: previews could not be extracted ({exc})")
