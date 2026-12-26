"""Deep scan: photos, videos and files a phone still holds outside its gallery, over standard ADB (no root).

Phone-recovery tools run this kind of scan when the phone is not rooted. What it searches, in shared storage only
(``Android/data`` and ``Android/obb`` are never read):

- Android's trash (``.trashed-*``, Android 11+) and app recycle bins: deleted for certain.
- Thumbnails whose photo or video is no longer in the phone's media index: previews of deleted photos. On Android 10+
  MediaProvider names a thumbnail after the media id (``Pictures/.thumbnails/<id>.jpg``), so this is exact.
- Thumbnail databases (``.thumbdata*``, Android 9 and older): each preview sits at ``id * 10000 + 13``.
- Every other hidden file in shared storage (for example WhatsApp ``.Shared`` and ``.Statuses``): complete media
  files are kept as they are, and other (container) files are carved for embedded images (JPEG/PNG), videos
  (MP4/MOV/3GP), audio (M4A/WAV) and PDF documents.

Everything found is compared with the gallery: images by a perceptual fingerprint (dHash) against the gallery's own
thumbnails, videos by size and SHA-256. Copies of what is still in the gallery are kept apart, so the result shows
what the phone no longer shows. Link previews and sticker thumbnails are skipped; they are never the owner's photos.

Honest limits: permanently deleted files (trash emptied or expired) cannot be read over USB on modern Android
(file-based encryption, TRIM); previews are small; "not in the gallery" does not prove a photo was deleted (it may be
chat media that was never saved); a few gallery photos without a thumbnail cannot be matched.

The phone is only read: one search, read-only media-index queries, ``adb pull``, and ``sha256sum`` of gallery videos
whose size equals a found video. Nothing on the device is changed.
"""

from __future__ import annotations

import io
import logging
import os
import posixpath
import re
import shlex
import shutil
import warnings
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from PIL import Image

from recoverx.adb.adb_client import AdbClient
from recoverx.adb.deleted_items import DeletedSource, _relative
from recoverx.adb.deleted_items import classify as classify_deleted
from recoverx.adb.shared_storage_export import normalize_shared_path
from recoverx.core.errors import AdbError, DeviceDisconnectedError, OperationCancelled, PathPolicyError
from recoverx.engines.carving.carver import CarvedCandidate, CarveSettings, SignatureCarver
from recoverx.engines.carving.types import FileType
from recoverx.sources.disk_image import DiskImageSource
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.utils.hashing import sha256_file
from recoverx.utils.paths import create_unique_dir, fits, open_new_file, safe_component, safe_subdir
from recoverx.validation import image_validator  # noqa: F401 - sets Pillow's decompression-bomb limit
from recoverx.validation.status import ValidationStatus

log = logging.getLogger(__name__)

_DONE = "__RECOVERX_DEEP_SCAN_DONE__"

#: One remote command built from fixed strings only. Lists every hidden file (a path segment starting with ".")
#: and every trash / recycle-bin hit in shared storage; Android/data and Android/obb are pruned.
DEEP_SEARCH_COMMAND = (
    "find /sdcard/ \\( -path /sdcard/Android/data -o -path /sdcard/Android/obb \\) -prune -o -type f "
    "\\( -path '*/.*' -o -ipath '*trash*' -o -ipath '*recycle*' \\) "
    "-exec stat -c '%s|%Y|%n' {} + 2>/dev/null; echo " + _DONE
)
SDK_COMMAND = "getprop ro.build.version.sdk"
# ``_data`` comes last: it may contain ", ", which would break parsing of a later column.
IMAGES_QUERY = "content query --uri content://media/external/images/media --projection _id:_size:_data"
VIDEOS_QUERY = "content query --uri content://media/external/video/media --projection _id:_size:_data"
LEGACY_IMAGE_THUMBS_QUERY = "content query --uri content://media/external/images/thumbnails --projection image_id:_data"
LEGACY_VIDEO_THUMBS_QUERY = "content query --uri content://media/external/video/thumbnails --projection video_id:_data"

MAX_FILE = 1 << 30  # larger hidden files are not worth copying for this purpose
MIN_IMAGE_SIDE = 40  # smaller images are icons and UI sprites, not photos
MATCH_DISTANCE = 6  # dHash bits that may differ between a photo and its gallery thumbnail
THUMBDATA_RECORD = 10_000  # android.media.MiniThumbFile: BYTES_PER_MINTHUMB
THUMBDATA_HEADER = 13  # flag (1) + magic (8) + length (4)
ANDROID_10 = 29

# Hidden folders that never hold the owner's photos: WhatsApp link previews and sticker thumbnails.
_SKIP_FOLDERS = {".links", ".stickerthumbs"}
_SKIP_NAMES = {".nomedia", ".database_uuid"}
_THUMB_DIRS = {"pictures": "images", "movies": "videos"}  # Android 10+: <dir>/.thumbnails/<id>.jpg

# File types carved out of container files (app caches, thumbnail databases, temp blobs) in shared storage.
# Images are fingerprinted and matched against the gallery; videos, audio and documents are kept as found.
_IMAGE_TYPES = (FileType.JPEG, FileType.PNG)
_CONTAINER_CARVE_TYPES = (FileType.JPEG, FileType.PNG, FileType.MP4, FileType.PDF, FileType.WAV)
_AUDIO_EXT = {"m4a", "m4b", "wav", "amr", "aac", "ogg", "mp3"}  # MP4 carver also yields .m4a audio


def _carved_kind(ext: str, ft: FileType) -> str:
    """Media category of a carved candidate, refined by its real extension (an .m4a is audio, not video)."""
    return "audio" if ext.lower() in _AUDIO_EXT else ft.kind
_ROW = re.compile(r"^Row: \d+ _id=(\d+), _size=(\d+|NULL), _data=(.*)$")
_LEGACY_ROW = re.compile(r"^Row: \d+ (?:image|video)_id=(\d+), _data=(.*)$")
_APPS = {"com.whatsapp": "WhatsApp", "com.whatsapp.w4b": "WA Business", "org.telegram.messenger": "Telegram"}


class Origin(str, Enum):
    ANDROID_TRASH = "android_trash"
    APP_RECYCLE_BIN = "app_recycle_bin"
    DELETED_PREVIEW = "deleted_preview"
    THUMBNAIL_DATABASE = "thumbnail_database"
    HIDDEN_FILE = "hidden_file"

    @property
    def label(self) -> str:
        return {"android_trash": "Android trash", "app_recycle_bin": "App recycle bin",
                "deleted_preview": "Preview of a deleted photo", "thumbnail_database": "Thumbnail database",
                "hidden_file": "Hidden app file"}[self.value]

    @property
    def folder(self) -> str:
        return {"android_trash": "Android trash", "app_recycle_bin": "App recycle bins",
                "deleted_preview": "Previews of deleted photos", "thumbnail_database": "Old thumbnail databases",
                "hidden_file": "Hidden app files"}[self.value]


NOT_IN_GALLERY_DIR = "Not in gallery"
IN_GALLERY_DIR = "Already in gallery"
CONTAINERS_DIR = "Containers"
_STAGING_DIR = "_incoming"


# --------------------------------------------------------------------------------------------- the phone's gallery
@dataclass(frozen=True)
class MediaEntry:
    media_id: int
    size: int | None
    path: str


@dataclass
class MediaIndex:
    """What the phone's media index (MediaStore) lists right now: the gallery."""

    available: bool
    sdk: int
    images: dict[int, MediaEntry] = field(default_factory=dict)
    videos: dict[int, MediaEntry] = field(default_factory=dict)
    legacy_thumbs: dict[str, int] = field(default_factory=dict)  # Android 9-: thumbnail path (relative) -> media id
    error: str = ""

    def has(self, media_id: int) -> bool:
        return media_id in self.images or media_id in self.videos


def parse_media_rows(text: str) -> dict[int, MediaEntry] | None:
    """Rows of ``content query ... --projection _id:_size:_data``; ``None`` when the query failed."""
    rows: dict[int, MediaEntry] = {}
    for line in text.splitlines():
        m = _ROW.match(line.rstrip("\r"))
        if m:
            media_id = int(m.group(1))
            rows[media_id] = MediaEntry(media_id, None if m.group(2) == "NULL" else int(m.group(2)), m.group(3))
    if rows or "No result found" in text:
        return rows
    return None


def parse_legacy_thumbs(text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in text.splitlines():
        m = _LEGACY_ROW.match(line.rstrip("\r"))
        if m:
            try:
                out[_relative(normalize_shared_path(m.group(2))).casefold()] = int(m.group(1))
            except PathPolicyError:
                continue
    return out


# --------------------------------------------------------------------------------------------- what to copy
@dataclass(frozen=True)
class Candidate:
    remote_path: str
    size: int
    modified: int
    origin: Origin
    original_name: str
    erase_after: int | None = None
    media_id: int | None = None  # thumbnails: the photo or video it shows

    @property
    def folder(self) -> str:
        return _relative(posixpath.dirname(self.remote_path))


@dataclass
class ScanPlan:
    candidates: list[Candidate] = field(default_factory=list)
    gallery_thumbs: list[Candidate] = field(default_factory=list)  # thumbnails of photos still in the gallery
    skipped: int = 0  # link previews, stickers, album art, marker and empty files
    unchecked_thumbs: int = 0  # thumbnails not checked because the media index could not be read


def _thumbnail_id(parts: list[str], index: MediaIndex) -> tuple[str, int] | None:
    """Android 10+: ``<Pictures|Movies>/.thumbnails/<id>.jpg`` -> (kind, media id)."""
    if index.sdk < ANDROID_10 or len(parts) != 3 or parts[1].casefold() != ".thumbnails":
        return None
    kind = _THUMB_DIRS.get(parts[0].casefold())
    m = re.fullmatch(r"(\d{1,12})\.jpg", parts[2], re.IGNORECASE)
    return (kind, int(m.group(1))) if kind and m else None


def classify_hit(path: str, size: int, modified: int, index: MediaIndex, plan: ScanPlan) -> None:
    """Sort one search hit into ``plan``: a candidate, a gallery thumbnail, or skipped."""
    try:
        norm = normalize_shared_path(path)
    except PathPolicyError:
        return  # outside shared storage or in Android/data, Android/obb: never read
    rel = _relative(norm)
    parts = rel.split("/")
    name, folders = parts[-1], [p.casefold() for p in parts[:-1]]
    if size <= 0 or size > MAX_FILE or name.casefold() in _SKIP_NAMES or _SKIP_FOLDERS.intersection(folders):
        plan.skipped += 1
        return
    deleted = classify_deleted(norm, size, modified)
    if deleted is not None:
        origin = Origin.ANDROID_TRASH if deleted.source is DeletedSource.ANDROID_TRASH else Origin.APP_RECYCLE_BIN
        plan.candidates.append(Candidate(norm, size, modified, origin, deleted.original_name, deleted.erase_after))
        return
    if folders[-1:] == [".thumbnails"] and folders[0] == "music":
        plan.skipped += 1  # album art of songs
        return
    if not index.available and (".thumbnails" in folders or name.casefold().startswith(".thumbdata")):
        plan.unchecked_thumbs += 1  # without the gallery list, previews of existing photos would be shown as found
        return
    thumb = _thumbnail_id(parts, index)
    if thumb is not None:
        kind, media_id = thumb
        if media_id in (index.images if kind == "images" else index.videos):
            plan.gallery_thumbs.append(Candidate(norm, size, modified, Origin.DELETED_PREVIEW, name, None, media_id))
        else:
            plan.candidates.append(Candidate(norm, size, modified, Origin.DELETED_PREVIEW, name, None, media_id))
        return
    if index.sdk < ANDROID_10 and ".thumbnails" in folders and rel.casefold() in index.legacy_thumbs:
        media_id = index.legacy_thumbs[rel.casefold()]
        target = plan.gallery_thumbs if index.has(media_id) else plan.candidates
        target.append(Candidate(norm, size, modified, Origin.DELETED_PREVIEW, name, None, media_id))
        return
    if name.casefold().startswith(".thumbdata"):
        plan.candidates.append(Candidate(norm, size, modified, Origin.THUMBNAIL_DATABASE, name))
        return
    if name.startswith(".") or any(f.startswith(".") for f in folders):
        plan.candidates.append(Candidate(norm, size, modified, Origin.HIDDEN_FILE, name))
        return
    plan.skipped += 1  # matched the broad search (e.g. "Trash Talk"), but neither hidden nor a recycle bin


def plan_scan(listing: str, index: MediaIndex) -> ScanPlan:
    plan = ScanPlan()
    seen: set[str] = set()
    for line in listing.splitlines():
        parts = line.rstrip("\r").split("|", 2)
        if len(parts) != 3 or not parts[0].isdigit() or not parts[1].lstrip("-").isdigit() or parts[2] in seen:
            continue
        seen.add(parts[2])
        classify_hit(parts[2], int(parts[0]), int(parts[1]), index, plan)
    plan.candidates.sort(key=lambda c: (c.origin.value, c.folder.casefold(), c.original_name.casefold()))
    return plan


# --------------------------------------------------------------------------------------------- file types, fingerprints
def sniff(head: bytes) -> tuple[str, str] | None:
    """(kind, extension) of a complete media or document file from its first bytes, else ``None``."""
    if head.startswith(b"\xff\xd8\xff"):
        return "photo", "jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "photo", "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "photo", "webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "photo", "gif"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"heic", b"heix", b"mif1", b"msf1", b"heim", b"heis"):
            return "photo", "heic"
        if brand in (b"M4A ", b"M4B "):
            return "audio", "m4a"
        if brand.startswith(b"3g"):
            return "video", "3gp"
        if brand == b"qt  ":
            return "video", "mov"
        return "video", "mp4"
    if head[:4] == b"\x1aE\xdf\xa3":
        return "video", "mkv"
    if head[:4] == b"OggS":
        return "audio", "ogg"
    if head[:3] == b"ID3":
        return "audio", "mp3"
    if head[:6] == b"#!AMR\n":
        return "audio", "amr"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio", "wav"
    if head[:5] == b"%PDF-":
        return "document", "pdf"
    if head[:11].upper() == b"BEGIN:VCARD":
        return "contact", "vcf"
    return None


def _dhash(img: Image.Image) -> int:
    px = img.resize((9, 8), Image.Resampling.BILINEAR).tobytes()
    bits = 0
    for y in range(8):
        row = px[y * 9:(y + 1) * 9]
        for x in range(8):
            bits = (bits << 1) | (row[x] > row[x + 1])
    return bits


def fingerprint(src: Path | bytes) -> tuple[int, int, tuple[int, ...]] | None:
    """(width, height, dHash at 0/90/180/270 degrees) of a decodable image, else ``None``."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(src) if isinstance(src, bytes) else src) as im:
                width, height = im.size
                if im.format == "JPEG":
                    im.draft("L", (64, 64))  # fast scaled decode
                small = im.convert("L").resize((32, 32), Image.Resampling.BILINEAR)
    except Exception:  # noqa: BLE001 - undecodable or a decompression bomb: not a usable image
        return None
    return width, height, tuple(_dhash(small.rotate(angle)) for angle in (0, 90, 180, 270))


def _too_plain(h: int) -> bool:
    """Blank or flat images give near-empty hashes that would 'match' any other flat image."""
    return h.bit_count() <= 2 or h.bit_count() >= 62


# --------------------------------------------------------------------------------------------- results
#: What a find is, in the order it is shown; the label is also the folder name used when finds are saved.
CATEGORIES = {"photo": "Photos", "video": "Videos", "audio": "Audio", "document": "Documents", "contact": "Contacts",
              "other": "Other files"}
# Only for files whose content was not recognised (e.g. a Word file in the trash): sorted by their name.
_CATEGORY_BY_EXT = {
    **dict.fromkeys(("doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "rtf", "txt", "csv", "epub"),
                    "document"),
    **dict.fromkeys(("mp3", "aac", "flac", "opus", "wma"), "audio"),
    **dict.fromkeys(("avi", "wmv", "mpg", "mpeg"), "video"),
}


@dataclass
class FoundItem:
    origin: Origin
    remote_path: str
    offset: int | None  # where it starts inside a container file; None for a whole file
    local_path: Path
    kind: str  # photo | video | audio | document
    file_type: str  # extension
    size: int
    sha256: str
    in_gallery: bool | None  # True: copy of a gallery item; False: not in the gallery; None: could not compare
    detail: str
    width: int = 0
    height: int = 0
    erase_after: int | None = None

    @property
    def evidence(self) -> tuple[str, str | None]:
        """(what the evidence shows, core recovery status or None when there is no evidence of deletion)."""
        if self.in_gallery is True:
            return "Still in the gallery (existing photo)", None
        if self.origin in (Origin.ANDROID_TRASH, Origin.APP_RECYCLE_BIN):
            return "Deleted - a full copy is still kept in a trash/recycle bin", "backup_available"
        if self.origin is Origin.DELETED_PREVIEW:
            return "Deleted - only a small preview survives (its photo is no longer on the phone)", "partially_recoverable"
        return "Not in the gallery - no proof it was deleted (may be chat/app media never saved)", None

    @property
    def category(self) -> str:
        """Key of ``CATEGORIES``: by content; by file name only when the content was not recognised."""
        if self.kind in CATEGORIES:
            return self.kind
        return _CATEGORY_BY_EXT.get(self.local_path.suffix.lstrip(".").casefold(), "other")

    @property
    def type_label(self) -> str:
        """Short type for captions: PDF, MP4, DOCX…"""
        ext = self.file_type if self.file_type not in ("", "?") else self.local_path.suffix.lstrip(".")
        return ext.upper() or "FILE"

    @property
    def app(self) -> str:
        """Short source name for captions: Trash, WhatsApp, WA status, Deleted photo…"""
        if self.origin is Origin.ANDROID_TRASH:
            return "Trash"
        if self.origin is Origin.APP_RECYCLE_BIN:
            return "Recycle bin"
        if self.origin is Origin.DELETED_PREVIEW:
            return "Deleted photo"
        if self.origin is Origin.THUMBNAIL_DATABASE:
            return "Old preview"
        rel = _relative(self.remote_path).split("/")
        low = [p.casefold() for p in rel]
        if len(rel) > 2 and low[:2] == ["android", "media"]:
            app = _APPS.get(rel[2], rel[2].split(".")[-1])
            if app == "WhatsApp" and ".statuses" in low:
                return "WA status"
            if app == "WhatsApp" and ".shared" in low:
                return "WA shared"
            return app
        return rel[0] if len(rel) > 1 else "Hidden file"


@dataclass
class DeepScanResult:
    destination: Path
    sdk: int
    index_available: bool
    gallery_photos: int = 0
    gallery_videos: int = 0
    gallery_thumbs: int = 0  # thumbnails of photos and videos still in the gallery (used for matching only)
    fingerprints: int = 0
    unchecked_thumbs: int = 0
    copied: int = 0  # files copied from the phone for analysis
    items: list[FoundItem] = field(default_factory=list)
    duplicates: int = 0
    too_small: int = 0
    no_media: int = 0  # hidden files that held no photo, video, audio or document
    skipped: int = 0
    errors: list[str] = field(default_factory=list)

    def count(self, origin: Origin, *, in_gallery: bool | None = None) -> int:
        return sum(1 for i in self.items if i.origin is origin and (in_gallery is None or i.in_gallery is in_gallery))

    @property
    def not_in_gallery(self) -> list[FoundItem]:
        return [i for i in self.items if i.in_gallery is not True]


# --------------------------------------------------------------------------------------------- the scanner
_MAX_BATCH_CHARS = 24_000  # Windows command lines are limited to 32 767 characters
_MAX_BATCH_FILES = 400


class DeepScanner:
    def __init__(self, client: AdbClient) -> None:
        self.client = client

    # ---- reading the phone (read-only) --------------------------------------------------------------------------
    def read_index(self, serial: str) -> MediaIndex:
        sdk_text = self.client.run(["shell", SDK_COMMAND], serial=serial, check=False).strip()
        sdk = int(sdk_text) if sdk_text.isdigit() else 0
        images = parse_media_rows(self.client.run(["shell", IMAGES_QUERY], serial=serial, timeout=120, check=False))
        videos = parse_media_rows(self.client.run(["shell", VIDEOS_QUERY], serial=serial, timeout=120, check=False))
        if images is None or videos is None:
            return MediaIndex(False, sdk, error="The phone's media list (MediaStore) could not be read.")
        index = MediaIndex(True, sdk, images, videos)
        if sdk < ANDROID_10:
            for query in (LEGACY_IMAGE_THUMBS_QUERY, LEGACY_VIDEO_THUMBS_QUERY):
                index.legacy_thumbs.update(parse_legacy_thumbs(
                    self.client.run(["shell", query], serial=serial, timeout=120, check=False)))
        return index

    def search(self, serial: str, index: MediaIndex, *, timeout: float = 300.0) -> ScanPlan:
        out = self.client.run(["shell", DEEP_SEARCH_COMMAND], serial=serial, timeout=timeout, check=False)
        if _DONE not in out:
            raise AdbError("The search on the phone did not finish. Reconnect the phone, unlock it and try again.")
        return plan_scan(out, index)

    def _remote_sha256(self, serial: str, path: str) -> str | None:
        try:
            norm = normalize_shared_path(path)
        except PathPolicyError:
            return None  # e.g. a video on an SD card: not compared
        out = self.client.run(["shell", "sha256sum " + shlex.quote(norm)], serial=serial, timeout=600, check=False)
        m = re.match(r"^([0-9a-f]{64})\s", out.strip())
        return m.group(1) if m else None

    # ---- copying (read-only on the phone) -----------------------------------------------------------------------
    def pull_files(self, serial: str, jobs: list[tuple[Candidate, Path]], *, cancel: CancelToken = NEVER,
                   progress: Callable[[str], None] | None = None) -> tuple[dict[str, Path], list[str]]:
        """Copy many files with few ``adb pull`` calls (one per folder and up to 400 files). Every copy is checked;
        a file adb could not read is retried alone, so its own error is reported. Never overwrites a local file."""
        done: dict[str, Path] = {}
        errors: list[str] = []
        singles: list[tuple[Candidate, Path]] = []
        batches: list[tuple[Path, list[Candidate]]] = []
        by_dir: dict[Path, list[Candidate]] = {}
        for cand, local_dir in jobs:
            by_dir.setdefault(local_dir, []).append(cand)
        for local_dir, cands in by_dir.items():
            local_dir.mkdir(parents=True, exist_ok=True)
            names: set[str] = set()
            batch: list[Candidate] = []
            chars = 0
            for cand in cands:
                name = posixpath.basename(cand.remote_path)
                if safe_component(name) != name or name.casefold() in names or not fits(local_dir / name) \
                        or (local_dir / name).exists():
                    singles.append((cand, local_dir))  # needs a local name of its own
                    continue
                names.add(name.casefold())
                if batch and (chars + len(cand.remote_path) + 3 > _MAX_BATCH_CHARS or len(batch) >= _MAX_BATCH_FILES):
                    batches.append((local_dir, batch))
                    batch, chars = [], 0
                batch.append(cand)
                chars += len(cand.remote_path) + 3
            if batch:
                batches.append((local_dir, batch))
        total, copied = len(jobs), 0
        for local_dir, batch in batches:
            cancel.raise_if_cancelled()
            res = self.client.run_cancellable(["pull", "-a", *[c.remote_path for c in batch], str(local_dir)],
                                              serial=serial, cancel=cancel)
            got = 0
            for cand in batch:
                path = local_dir / posixpath.basename(cand.remote_path)
                if path.is_file() and path.stat().st_size > 0:
                    done[cand.remote_path] = path
                    got += 1
                else:  # adb leaves an empty file behind when it cannot read a source
                    path.unlink(missing_ok=True)
                    singles.append((cand, local_dir))
            if got == 0 and res.returncode != 0 and re.search(r"device .*not found|no devices|offline",
                                                              res.stderr or "", re.IGNORECASE):
                raise DeviceDisconnectedError("The phone was disconnected during the copy. Reconnect it and start the scan again.")
            copied += len(batch)
            if progress:
                progress(f"Copied {copied} of {total} file(s)…")
        for cand, local_dir in singles:
            cancel.raise_if_cancelled()
            path, fh = open_new_file(local_dir, posixpath.basename(cand.remote_path))
            fh.close()
            try:
                res = self.client.run_cancellable(["pull", "-a", cand.remote_path, str(path)], serial=serial,
                                                  cancel=cancel)
            except (OperationCancelled, AdbError):
                path.unlink(missing_ok=True)
                raise
            if res.returncode != 0 or not path.is_file() or path.stat().st_size == 0:
                path.unlink(missing_ok=True)
                errors.append(f"{cand.remote_path}: {(res.stderr or res.stdout).strip()[:300] or 'copy failed'}")
            else:
                done[cand.remote_path] = path
        return done, errors

    # ---- the scan -----------------------------------------------------------------------------------------------
    def run(self, serial: str, dest_parent: Path, folder_name: str, *,
            progress: Callable[[str], None] | None = None, cancel: CancelToken = NEVER) -> DeepScanResult:
        if not dest_parent.is_dir():
            raise PathPolicyError(f"Destination does not exist: {dest_parent}")
        say = progress or (lambda _m: None)
        say("Reading the phone's media list (what the gallery shows)…")
        index = self.read_index(serial)
        cancel.raise_if_cancelled()
        say("Searching shared storage for trash, recycle bins, thumbnails and hidden app files…")
        plan = self.search(serial, index)
        cancel.raise_if_cancelled()
        dest = create_unique_dir(dest_parent, folder_name)
        result = DeepScanResult(dest, index.sdk, index.available, len(index.images), len(index.videos),
                                len(plan.gallery_thumbs), unchecked_thumbs=plan.unchecked_thumbs, skipped=plan.skipped)
        staging = dest / _STAGING_DIR
        needs_gallery = any(c.origin in (Origin.HIDDEN_FILE, Origin.THUMBNAIL_DATABASE) for c in plan.candidates)
        gallery = (self._gallery_fingerprints(serial, plan, staging / "gallery", result, cancel, say)
                   if needs_gallery else [])
        result.fingerprints = len(gallery)

        jobs = [(c, _local_dir(staging / c.origin.value, c.folder)) for c in plan.candidates]
        say(f"Copying {len(jobs)} file(s) for analysis…")
        local, errors = self.pull_files(serial, jobs, cancel=cancel, progress=say)
        result.errors.extend(errors)
        result.copied = len(local)
        seen: set[str] = set()
        carver = SignatureCarver(CarveSettings(file_types=_CONTAINER_CARVE_TYPES))
        video_sizes: dict[int, list[MediaEntry]] = {}
        for entry in index.videos.values():
            if entry.size:
                video_sizes.setdefault(entry.size, []).append(entry)
        say("Comparing what was found with the gallery…")
        for n, cand in enumerate(plan.candidates, 1):
            cancel.raise_if_cancelled()
            path = local.get(cand.remote_path)
            if path is None:
                continue
            try:
                self._analyse(serial, cand, path, dest, result, seen, gallery, index, video_sizes, carver, cancel)
            except OperationCancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - one bad file must not stop the scan
                result.errors.append(f"{cand.remote_path}: could not be analysed ({exc})")
            if n % 50 == 0:
                say(f"Analysed {n} of {len(plan.candidates)} file(s)…")
        shutil.rmtree(staging, ignore_errors=True)  # only RecoverX's own working copies; results were moved out
        log.info("deep scan finished", extra={"fields": {
            "items": len(result.items), "not_in_gallery": len(result.not_in_gallery), "copied": result.copied,
            "duplicates": result.duplicates, "errors": len(result.errors)}})
        return result

    def _gallery_fingerprints(self, serial: str, plan: ScanPlan, folder: Path, result: DeepScanResult,
                              cancel: CancelToken, say: Callable[[str], None]) -> list[tuple[int, int]]:
        """dHash of every thumbnail of a photo still in the gallery. The copies are deleted afterwards."""
        if not plan.gallery_thumbs:
            return []
        say(f"Reading {len(plan.gallery_thumbs)} gallery thumbnails to recognise photos still on the phone…")
        local, errors = self.pull_files(serial, [(c, folder) for c in plan.gallery_thumbs], cancel=cancel,
                                        progress=lambda m: say("Gallery thumbnails: " + m))
        result.errors.extend(errors)
        out: list[tuple[int, int]] = []
        for cand in plan.gallery_thumbs:
            path = local.get(cand.remote_path)
            fp = fingerprint(path) if path else None
            if fp and cand.media_id is not None:
                out.append((fp[2][0], cand.media_id))
        shutil.rmtree(folder, ignore_errors=True)
        return out

    def _analyse(self, serial: str, cand: Candidate, path: Path, dest: Path, result: DeepScanResult, seen: set[str],
                 gallery: list[tuple[int, int]], index: MediaIndex, video_sizes: dict[int, list[MediaEntry]],
                 carver: SignatureCarver, cancel: CancelToken) -> None:
        with open(path, "rb") as fh:
            head = fh.read(32)
        kind = sniff(head)
        if cand.origin in (Origin.ANDROID_TRASH, Origin.APP_RECYCLE_BIN):
            self._keep_whole(cand, path, dest, result, seen, kind, False, "Deleted: still kept in a trash or recycle bin",
                             cancel)
            return
        if cand.origin is Origin.DELETED_PREVIEW:
            self._keep_whole(cand, path, dest, result, seen, kind or ("photo", "jpg"), False,
                             f"Its photo or video (media id {cand.media_id}) is no longer on the phone", cancel)
            return
        if kind is not None and cand.origin is Origin.HIDDEN_FILE:
            if kind[0] == "photo":
                fp = fingerprint(path)
                if fp is None and kind[1] != "heic":
                    kind = None  # damaged or not really an image: search it for embedded images instead
                elif fp is not None and min(fp[0], fp[1]) < MIN_IMAGE_SIDE:
                    result.too_small += 1
                    path.unlink(missing_ok=True)
                    return
                else:
                    in_gallery, detail = _compare(fp, gallery)
                    self._keep_whole(cand, path, dest, result, seen, kind, in_gallery, detail, cancel, fp)
                    return
            if kind is not None and kind[0] == "video":
                in_gallery, detail = self._compare_video(serial, path, index, video_sizes, cancel)
                self._keep_whole(cand, path, dest, result, seen, kind, in_gallery, detail, cancel)
                return
            if kind is not None:
                self._keep_whole(cand, path, dest, result, seen, kind, None, "Not a photo or video: not compared",
                                 cancel)
                return
        # A container (thumbnail database, app cache, temporary file): extract the images it holds.
        found = self._carve(cand, path, dest, result, seen, gallery, index, carver, cancel)
        if found:
            _place(path, _local_dir(dest / CONTAINERS_DIR, cand.folder), cand.original_name)
        else:
            result.no_media += 1
            path.unlink(missing_ok=True)

    def _compare_video(self, serial: str, path: Path, index: MediaIndex, video_sizes: dict[int, list[MediaEntry]],
                       cancel: CancelToken) -> tuple[bool | None, str]:
        if not index.available:
            return None, "The gallery could not be read: not compared"
        same_size = video_sizes.get(path.stat().st_size, [])
        if not same_size:
            return None, "No gallery video has the same size (a re-encoded copy cannot be recognised)"
        digest = sha256_file(path, cancel=cancel)
        for entry in same_size:
            if self._remote_sha256(serial, entry.path) == digest:
                return True, f"Same bytes as gallery video {posixpath.basename(entry.path)}"
        return None, "A gallery video has the same size but different content"

    def _keep_whole(self, cand: Candidate, path: Path, dest: Path, result: DeepScanResult, seen: set[str],
                    kind: tuple[str, str] | None, in_gallery: bool | None, detail: str, cancel: CancelToken,
                    fp: tuple[int, int, tuple[int, ...]] | None = None) -> None:
        digest = sha256_file(path, cancel=cancel)
        if digest in seen:
            result.duplicates += 1
            path.unlink(missing_ok=True)
            return
        seen.add(digest)
        kind_name, ext = kind or ("file", "")
        if fp is None and kind_name == "photo":
            fp = fingerprint(path)
        name = cand.original_name
        if ext and not name.casefold().endswith("." + ext) and not (ext == "jpg" and name.casefold().endswith(".jpeg")):
            name = f"{name}.{ext}"
        top = IN_GALLERY_DIR if in_gallery is True else NOT_IN_GALLERY_DIR
        final = _place(path, _local_dir(dest / top / cand.origin.folder, cand.folder), name)
        result.items.append(FoundItem(cand.origin, cand.remote_path, None, final, kind_name, ext or "?",
                                      final.stat().st_size, digest, in_gallery, detail,
                                      fp[0] if fp else 0, fp[1] if fp else 0, cand.erase_after))

    def _carve(self, cand: Candidate, path: Path, dest: Path, result: DeepScanResult, seen: set[str],
               gallery: list[tuple[int, int]], index: MediaIndex, carver: SignatureCarver,
               cancel: CancelToken) -> int:
        found: list[CarvedCandidate] = []
        kept = 0
        with DiskImageSource(path) as src:
            carver.carve(src, found.append, cancel=cancel)
            for c in found:
                if c.validation.status not in (ValidationStatus.VALIDATED, ValidationStatus.PARTIALLY_VALID):
                    continue
                if c.sha256 in seen:
                    result.duplicates += 1
                    continue
                data = src.read_at(c.offset, c.length)
                ext = c.extension
                is_image = c.file_type in _IMAGE_TYPES
                partial = c.validation.status is ValidationStatus.PARTIALLY_VALID
                origin = cand.origin
                if is_image:
                    fp = fingerprint(data)
                    if fp is None or min(fp[0], fp[1]) < MIN_IMAGE_SIDE:
                        result.too_small += 1
                        continue
                    in_gallery, detail = _compare(fp, gallery)
                    width, height = fp[0], fp[1]
                    kind = "photo"
                    if cand.origin is Origin.THUMBNAIL_DATABASE and (c.offset - THUMBDATA_HEADER) % THUMBDATA_RECORD == 0:
                        media_id = (c.offset - THUMBDATA_HEADER) // THUMBDATA_RECORD
                        if index.available and index.has(media_id):
                            in_gallery, detail = True, f"Preview of gallery item #{media_id}"
                        elif index.available:
                            in_gallery, detail = False, f"Its photo (media id {media_id}) is no longer on the phone"
                            origin = Origin.DELETED_PREVIEW
                else:  # video, audio or document carved from inside a container file: kept as found, not compared
                    kind = _carved_kind(ext, c.file_type)
                    width = height = 0
                    in_gallery = None
                    detail = f"{c.file_type.label} recovered from inside {cand.original_name}"
                    if partial:
                        detail += " (may be incomplete: trailing bytes could belong to other data)"
                seen.add(c.sha256)
                top = IN_GALLERY_DIR if in_gallery is True else NOT_IN_GALLERY_DIR
                stem = cand.original_name.lstrip(".").rsplit(".", 1)[0] or kind
                out_dir = _local_dir(dest / top / origin.folder, cand.folder)
                out_dir.mkdir(parents=True, exist_ok=True)
                out, fh = open_new_file(out_dir, f"{stem}_{c.offset:08X}.{ext}")
                with fh:
                    fh.write(data)
                result.items.append(FoundItem(origin, cand.remote_path, c.offset, out, kind, ext,
                                              len(data), c.sha256, in_gallery, detail, width, height))
                kept += 1
        return kept


def _compare(fp: tuple[int, int, tuple[int, ...]] | None, gallery: list[tuple[int, int]]) -> tuple[bool | None, str]:
    """Is this image one of the gallery's photos? Compares its dHash (any rotation) with every gallery thumbnail."""
    if fp is None:
        return None, "Could not be decoded: not compared with the gallery"
    if not gallery:
        return None, "The gallery has no thumbnails to compare with"
    if _too_plain(fp[2][0]):
        return None, "Too plain to compare with the gallery"
    best, best_id = 65, None
    for h in fp[2]:
        for g, media_id in gallery:
            d = (h ^ g).bit_count()
            if d < best:
                best, best_id = d, media_id
                if d == 0:
                    break
    if best <= MATCH_DISTANCE:
        return True, f"Looks the same as gallery item #{best_id}"
    return False, "No similar photo in the gallery"


def _local_dir(root: Path, phone_folder: str) -> Path:
    return safe_subdir(root, phone_folder.split("/"))


def _place(src: Path, directory: Path, name: str) -> Path:
    """Move a working copy to its result folder under a free name (never replaces another result)."""
    directory.mkdir(parents=True, exist_ok=True)
    target, fh = open_new_file(directory, name)  # reserves the name
    fh.close()
    os.replace(src, target)
    return target
