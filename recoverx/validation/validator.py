"""Dispatch a carved candidate to its format validator."""

from __future__ import annotations

import logging

from recoverx.core.errors import OperationCancelled
from recoverx.engines.carving.types import Boundary, FileType
from recoverx.sources.base import ByteSource
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.validation.image_validator import validate_image
from recoverx.validation.media_validators import validate_mp4, validate_wav, validate_zip
from recoverx.validation.pdf_validator import validate_pdf
from recoverx.validation.status import ValidationResult, ValidationStatus

log = logging.getLogger(__name__)


def validate_candidate(file_type: FileType, data: ByteSource, boundary: Boundary, *, max_decode_bytes: int,
                       cancel: CancelToken = NEVER) -> ValidationResult:
    """Never raises for malformed content: failures become CORRUPTED / NOT_VALIDATED. Raises only when cancelled."""
    try:
        if file_type in (FileType.JPEG, FileType.PNG):
            return validate_image(file_type, data, boundary, max_decode_bytes)
        if file_type is FileType.PDF:
            return validate_pdf(data, boundary)
        if file_type is FileType.ZIP:
            return validate_zip(data, boundary, max_decode_bytes, cancel)
        if file_type is FileType.MP4:
            return validate_mp4(data, boundary, max_decode_bytes)
        if file_type is FileType.WAV:
            return validate_wav(data, boundary, max_decode_bytes)
        return ValidationResult(ValidationStatus.UNSUPPORTED, f"No validator for {file_type.value}")
    except OperationCancelled:
        raise
    except MemoryError:
        return ValidationResult(ValidationStatus.NOT_VALIDATED, "Validation ran out of memory; candidate kept unvalidated.")
    except Exception as exc:  # validator bug or hostile input must not kill the scan
        log.exception("validator failure", extra={"fields": {"file_type": file_type.value}})
        return ValidationResult(ValidationStatus.NOT_VALIDATED, f"Validator error: {exc}")
