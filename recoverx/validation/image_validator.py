"""JPEG and PNG validation: structure walk result + full Pillow decode.

Pillow decoding runs on untrusted bytes, so it is bounded by a byte limit and
by Pillow's pixel-count limit (decompression-bomb protection).
"""

from __future__ import annotations

import io
import logging
import warnings

from PIL import Image

from recoverx.engines.carving.types import Boundary, FileType
from recoverx.sources.base import ByteSource
from recoverx.validation.status import ValidationResult, ValidationStatus

log = logging.getLogger(__name__)

# 64 megapixels: generous for phone photos, refuses decompression bombs.
Image.MAX_IMAGE_PIXELS = 64_000_000


def _decode(data: bytes) -> tuple[bool, str]:
    """Return (ok, message). Fully decodes the image in memory."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            with Image.open(io.BytesIO(data)) as im:
                fmt = im.format
                size = im.size
                im.load()
            return True, f"decoded {fmt} {size[0]}x{size[1]}"
        except (Image.DecompressionBombError, Image.DecompressionBombWarning):
            return False, "bomb"
        except Exception as exc:  # any decoder error means the content is damaged
            return False, f"decoder error: {exc}"


def render_thumbnail(data: bytes, max_side: int = 420) -> bytes:
    """Decode untrusted image bytes (pixel-limit protected) into a small PNG for display."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data)) as im:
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
    ok, msg = _decode(data_source.read_at(0, data_source.size))
    checks.append("full decode")
    if msg == "bomb":
        return ValidationResult(ValidationStatus.NOT_VALIDATED, "Image dimensions exceed the pixel safety limit; not decoded.", checks)
    if not ok:
        return ValidationResult(ValidationStatus.CORRUPTED, f"Structure intact but {msg}", checks)
    if ancillary:
        return ValidationResult(ValidationStatus.PARTIALLY_VALID, f"{msg}; " + "; ".join(boundary.notes), checks)
    return ValidationResult(ValidationStatus.VALIDATED, msg.capitalize() + ".", checks)
