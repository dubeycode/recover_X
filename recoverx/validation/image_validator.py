"""JPEG and PNG validation: structure walk result, full Pillow decode, and a strict check of the coded data.

Decoding runs on untrusted bytes, so it is bounded by a byte limit and by a pixel limit (decompression-bomb
protection). Baseline JPEGs above that limit - phones take 108 and 200 megapixel photos - are decoded at an eighth of
their size: every coded byte is still read, but the picture in memory stays small.
"""

from __future__ import annotations

import io
import logging
import warnings

from PIL import Image, JpegImagePlugin

from recoverx.engines.carving.types import Boundary, FileType
from recoverx.sources.base import ByteSource
from recoverx.validation.jpeg_strict import check_jpeg
from recoverx.validation.status import ValidationResult, ValidationStatus

log = logging.getLogger(__name__)

# 64 megapixels: the largest picture decoded at full size, here and everywhere else Pillow is used.
Image.MAX_IMAGE_PIXELS = 64_000_000
# Largest baseline JPEG, decoded at reduced size.
LARGE_JPEG_PIXELS = 256_000_000

_TOO_LARGE = (Image.DecompressionBombError, Image.DecompressionBombWarning)


def _open(data: bytes) -> Image.Image:
    """Open an untrusted picture, or raise a decompression-bomb error when it is above the limits."""
    try:
        return Image.open(io.BytesIO(data))
    except _TOO_LARGE:
        if not data.startswith(b"\xff\xd8\xff"):
            raise
    im = JpegImagePlugin.JpegImageFile(io.BytesIO(data))
    w, h = im.size
    if w * h > LARGE_JPEG_PIXELS or im.info.get("progressive"):  # progressive decoding needs memory for every pixel
        raise Image.DecompressionBombError(f"{w}x{h} JPEG is above the pixel limit")
    im.draft(im.mode, (max(1, w // 8), max(1, h // 8)))
    return im


def _decode(data: bytes) -> tuple[bool, str]:
    """Return (ok, message). Decodes the whole image in memory."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            with _open(data) as im:
                fmt = im.format
                size = im.size
                im.load()
            return True, f"decoded {fmt} {size[0]}x{size[1]}"
        except _TOO_LARGE:
            return False, "bomb"
        except Exception as exc:  # any decoder error means the content is damaged
            return False, f"decoder error: {exc}"


def render_thumbnail(data: bytes, max_side: int = 420) -> bytes:
    """Decode untrusted image bytes (pixel-limit protected) into a small PNG for display."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with _open(data) as im:
            im.thumbnail((max_side, max_side))
            out = io.BytesIO()
            im.convert("RGB").save(out, "PNG")
            return out.getvalue()


def validate_image(file_type: FileType, data_source: ByteSource, boundary: Boundary, max_decode_bytes: int) -> ValidationResult:
    checks = ["signature", "structure walk"]
    if file_type is FileType.PNG:
        checks.append("chunk CRC-32")
    if not boundary.end_found:
        status = ValidationStatus.INCOMPLETE if boundary.structure_ok else ValidationStatus.CORRUPTED
        return ValidationResult(status, "; ".join(boundary.notes) or "end marker not found", checks)
    if not boundary.structure_ok:
        return ValidationResult(ValidationStatus.CORRUPTED, "; ".join(boundary.notes) or "structure invalid", checks)

    critical = int(boundary.extra.get("critical_crc_failures", 0))
    ancillary = int(boundary.extra.get("crc_failures", 0)) - critical
    if critical:
        return ValidationResult(ValidationStatus.CORRUPTED, "; ".join(boundary.notes), checks)

    if data_source.size > max_decode_bytes:
        return ValidationResult(
            ValidationStatus.NOT_VALIDATED,
            f"Structure intact, but {data_source.size} bytes exceeds the decode safety limit ({max_decode_bytes}).",
            checks,
        )
    data = data_source.read_at(0, data_source.size)
    ok, msg = _decode(data)
    checks.append("full decode")
    if msg == "bomb":
        return ValidationResult(ValidationStatus.NOT_VALIDATED, "Image dimensions exceed the pixel safety limit; not decoded.", checks)
    if not ok:
        return ValidationResult(ValidationStatus.CORRUPTED, f"Structure intact but {msg}", checks)
    if ancillary:
        return ValidationResult(ValidationStatus.PARTIALLY_VALID, f"{msg}; " + "; ".join(boundary.notes), checks)
    if file_type is FileType.PNG:  # the chunk CRCs cover every byte
        return ValidationResult(ValidationStatus.VALIDATED, msg.capitalize() + ".", checks, verified=True)
    strict = check_jpeg(data)
    if strict is None:
        return ValidationResult(ValidationStatus.VALIDATED, msg.capitalize() + ".", checks,
                                unverified="the picture data could not be checked strictly; damaged areas are possible")
    checks.append(strict.checker)
    if not strict.intact:
        return ValidationResult(
            ValidationStatus.PARTIALLY_VALID,
            f"The picture opens, but part of its data is damaged or belongs to another file: {strict.detail}.", checks)
    return ValidationResult(ValidationStatus.VALIDATED, msg.capitalize() + ".", checks, no_damage_found=True,
                            unverified="no damage found, but JPEG has no checksum: data of another photo inside this "
                                       "one can go unnoticed, so look at the picture")
