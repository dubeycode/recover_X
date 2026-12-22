"""Raw disk-image source (``.img``, ``.dd``, ``.raw``, ``.bin``...).

The image is opened with mode ``rb`` only and is never written. Raw physical
devices (``\\\\.\\PhysicalDriveN``) are intentionally refused in this version:
the operator must first create an image with a dedicated imaging tool, which
preserves the original card.
"""

from __future__ import annotations

import os
import stat
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from recoverx.core.errors import SourceError
from recoverx.sources.base import ByteSource

# Container formats that are NOT raw images. Scanning them raw would look at
# compressed/encoded container bytes, so we warn instead of pretending.
_CONTAINER_MAGIC: list[tuple[int, bytes, str]] = [
    (0, b"EVF\x09\x0d\x0a\xff\x00", "EnCase E01 evidence container"),
    (0, b"vhdxfile", "Hyper-V VHDX virtual disk"),
    (0, b"KDMV", "VMware VMDK sparse extent"),
    (0, b"QFI\xfb", "QEMU QCOW2 image"),
    (0, b"PK\x03\x04", "ZIP archive (not a raw disk image)"),
    (0, b"7z\xbc\xaf\x27\x1c", "7-Zip archive (not a raw disk image)"),
]


@dataclass(frozen=True)
class ImageMetadata:
    path: str
    size_bytes: int
    modified_utc: str
    read_only_attribute: bool
    container_warning: str | None


class DiskImageSource(ByteSource):
    def __init__(self, path: str | Path) -> None:
        raw = str(path)
        if raw.startswith(("\\\\.\\", "\\\\?\\GLOBALROOT", "//./")):
            raise SourceError(
                "Direct device access is not supported in this version. "
                "Create a disk image of the card first, then select the image file."
            )
        self._path = Path(raw)
        if not self._path.is_file():
            raise SourceError(f"Image file not found: {self._path}")
        try:
            self._fh = open(self._path, "rb", buffering=0)  # read-only, unbuffered
        except OSError as exc:
            raise SourceError(f"Cannot open image read-only: {exc}") from exc
        self._size = os.fstat(self._fh.fileno()).st_size
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path

    @property
    def size(self) -> int:
        return self._size

    def read_at(self, offset: int, length: int) -> bytes:
        if offset < 0 or length < 0:
            raise ValueError("negative offset/length")
        if offset >= self._size or length == 0:
            return b""
        length = min(length, self._size - offset)
        parts: list[bytes] = []
        with self._lock:
            self._fh.seek(offset)
            remaining = length
            while remaining > 0:
                block = self._fh.read(remaining)
                if not block:
                    break
                parts.append(block)
                remaining -= len(block)
        return b"".join(parts)

    def metadata(self) -> ImageMetadata:
        st = os.stat(self._path)
        head = self.read_at(0, 16)
        warning = next((label for off, magic, label in _CONTAINER_MAGIC if head[off:].startswith(magic)), None)
        if warning is None and self._size >= 512:
            if self.read_at(self._size - 512, 8) == b"conectix":
                warning = "Microsoft VHD virtual disk (fixed VHD data may still be raw)"
        return ImageMetadata(
            path=str(self._path),
            size_bytes=self._size,
            modified_utc=datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
            read_only_attribute=not bool(st.st_mode & stat.S_IWRITE),
            container_warning=warning,
        )

    def close(self) -> None:
        fh = getattr(self, "_fh", None)
        if fh is not None and not fh.closed:
            fh.close()
