"""Shared carving types."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class FileType(str, Enum):
    JPEG = "jpeg"
    PNG = "png"
    PDF = "pdf"
    ZIP = "zip"
    MP4 = "mp4"
    WAV = "wav"

    @property
    def extension(self) -> str:
        """Default extension; a walker may refine it (``Boundary.extra['ext']``, e.g. docx, mov)."""
        return {"jpeg": "jpg", "png": "png", "pdf": "pdf", "zip": "zip", "mp4": "mp4", "wav": "wav"}[self.value]

    @property
    def label(self) -> str:
        return {"jpeg": "JPEG image", "png": "PNG image", "pdf": "PDF document", "zip": "ZIP archive / Office document",
                "mp4": "MP4 / MOV video", "wav": "WAV audio"}[self.value]

    @property
    def kind(self) -> str:
        """Media category used in results (photo | video | audio | document | archive)."""
        return {"jpeg": "photo", "png": "photo", "pdf": "document", "zip": "archive",
                "mp4": "video", "wav": "audio"}[self.value]

    @classmethod
    def from_extension(cls, ext: str) -> FileType | None:
        """File type implied by a file-name extension (from filesystem metadata), if any carver handles it."""
        return _BY_EXT.get(ext.lower().lstrip("."))


LIMIT_NOTE = (
    "length stops at the size limit or source end, not at a real file end; "
    "trailing bytes may be unrelated data"
)


@dataclass
class Boundary:
    """Result of walking a candidate's structure from its header.

    ``plausible`` is False when the header hit is rejected as a false positive
    (the bytes after the signature do not follow the format at all). Such hits
    are counted in scan statistics but not stored as findings.
    """

    plausible: bool
    length: int
    end_found: bool
    structure_ok: bool
    notes: list[str] = field(default_factory=list)
    extra: dict[str, int | str] = field(default_factory=dict)

    @classmethod
    def reject(cls, note: str) -> Boundary:
        return cls(plausible=False, length=0, end_found=False, structure_ok=False, notes=[note])


_BY_EXT: dict[str, FileType] = {
    "jpg": FileType.JPEG, "jpeg": FileType.JPEG, "jpe": FileType.JPEG, "png": FileType.PNG, "pdf": FileType.PDF,
    "zip": FileType.ZIP, "docx": FileType.ZIP, "xlsx": FileType.ZIP, "pptx": FileType.ZIP, "odt": FileType.ZIP,
    "ods": FileType.ZIP, "odp": FileType.ZIP, "epub": FileType.ZIP, "apk": FileType.ZIP, "jar": FileType.ZIP,
    "mp4": FileType.MP4, "m4v": FileType.MP4, "m4a": FileType.MP4, "mov": FileType.MP4, "3gp": FileType.MP4,
    "3g2": FileType.MP4, "wav": FileType.WAV,
}
