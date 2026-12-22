"""Validation statuses shown to operators and stored with every finding.

Validation checks structure and decodability. It never proves that a file is
the original, complete, or unaltered version of what the user lost.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class ValidationStatus(str, Enum):
    FOUND = "found"  # signature + boundary found, no validation run yet
    VALIDATED = "validated"  # all structural checks (and decode where available) passed
    PARTIALLY_VALID = "partially_valid"  # usable with defects (e.g. ancillary CRC error)
    CORRUPTED = "corrupted"  # end found but structure/decode checks failed
    INCOMPLETE = "incomplete"  # end marker not found (truncated / fragmented / overwritten)
    DUPLICATE = "duplicate"  # same content hash as an earlier finding (stored separately)
    UNSUPPORTED = "unsupported"  # format recognised but no validator yet
    NOT_VALIDATED = "not_validated"  # validation skipped (e.g. above decode safety limit)

    @property
    def label(self) -> str:
        return _LABELS[self]

    @property
    def explanation(self) -> str:
        return _EXPLAIN[self]


_LABELS = {
    ValidationStatus.FOUND: "Found (candidate)",
    ValidationStatus.VALIDATED: "Validated",
    ValidationStatus.PARTIALLY_VALID: "Partially valid",
    ValidationStatus.CORRUPTED: "Corrupted",
    ValidationStatus.INCOMPLETE: "Incomplete",
    ValidationStatus.DUPLICATE: "Duplicate",
    ValidationStatus.UNSUPPORTED: "Unsupported",
    ValidationStatus.NOT_VALIDATED: "Not validated",
}

_EXPLAIN = {
    ValidationStatus.FOUND: "A file signature was found; the candidate has not been checked.",
    ValidationStatus.VALIDATED: "Structure checks passed (and decoding, for images). This does not prove the file is the original.",
    ValidationStatus.PARTIALLY_VALID: "The file is readable but has defects; some content may be damaged.",
    ValidationStatus.CORRUPTED: "An end marker exists but structure or decoding failed.",
    ValidationStatus.INCOMPLETE: "No end marker was found; the file may be fragmented, truncated or overwritten.",
    ValidationStatus.DUPLICATE: "Identical bytes were already found elsewhere in this scan.",
    ValidationStatus.UNSUPPORTED: "This format has no validator yet.",
    ValidationStatus.NOT_VALIDATED: "Validation was skipped; see the detail for the reason.",
}


@dataclass
class ValidationResult:
    status: ValidationStatus
    detail: str
    checks: list[str] = field(default_factory=list)  # checks that actually ran

    def summary(self) -> str:
        ran = f" Checks: {', '.join(self.checks)}." if self.checks else ""
        return f"{self.detail}{ran}"
