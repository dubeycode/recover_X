"""PDF structural validation.

Checks header version, final ``%%EOF``, and that the last ``startxref`` points
at a cross-reference table or stream inside the carved bytes. Page content
streams are NOT parsed, so a "validated" PDF may still contain damaged pages.
"""

from __future__ import annotations

import re

from recoverx.engines.carving.types import Boundary
from recoverx.sources.base import ByteSource
from recoverx.validation.status import ValidationResult, ValidationStatus

_STARTXREF = re.compile(rb"startxref\s+(\d{1,15})\s+%%EOF")
_XREF_STREAM = re.compile(rb"\s*\d{1,10}\s+\d{1,5}\s+obj\b")


def validate_pdf(data_source: ByteSource, boundary: Boundary) -> ValidationResult:
    checks = ["signature", "%%EOF search"]
    if not boundary.end_found:
        return ValidationResult(ValidationStatus.INCOMPLETE, "; ".join(boundary.notes) or "%%EOF not found", checks)

    size = data_source.size
    tail = data_source.read_at(max(0, size - 4096), 4096)
    matches = list(_STARTXREF.finditer(tail))
    checks.append("startxref → xref check")
    if not matches:
        return ValidationResult(
            ValidationStatus.PARTIALLY_VALID,
            "%%EOF present but no startxref pointer; a PDF reader may need to rebuild the cross-reference table.",
            checks,
        )
    xref_offset = int(matches[-1].group(1))
    if xref_offset >= size:
        return ValidationResult(
            ValidationStatus.PARTIALLY_VALID,
            f"startxref points beyond the carved data ({xref_offset} ≥ {size}); file may be incomplete or reassembled.",
            checks,
        )
    probe = data_source.read_at(xref_offset, 32)
    if probe.startswith(b"xref") or _XREF_STREAM.match(probe):
        note = "; ".join(boundary.notes)
        enc = " Encrypted PDF (/Encrypt present)." if b"/Encrypt" in tail else ""
        return ValidationResult(
            ValidationStatus.VALIDATED,
            f"PDF {boundary.extra.get('version', '?')}: cross-reference found at declared offset.{enc}"
            + (f" {note}." if note else "")
            + " Page contents not parsed.",
            checks,
            unverified="the page contents are not checked; damaged pages are possible",
        )
    return ValidationResult(
        ValidationStatus.PARTIALLY_VALID,
        "startxref does not point to a cross-reference section; the file may open only with repair.",
        checks,
    )
