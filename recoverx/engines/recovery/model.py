"""Recovery candidate model and the rules that turn evidence into labels.

Every engine produces ``RecoveryCandidate`` records with the same fields, and
``assess()`` is the only place where confidence, completeness and the
customer-facing recovery status are decided. The rules are deliberately
conservative:

- **Recoverable** only when content was actually reconstructed *and* its
  structure validated (``validated``). A matching signature is never enough.
- **Complete** only when checksums cover all content and match (PNG, ZIP;
  ``ValidationResult.verified``). JPEG, videos, PDFs, WAV and text have no
  checksum: their completeness is "unknown", with the reason.
- **High** confidence additionally needs a known layout (cluster chain,
  NoFatChain flag, extent tree, or a one-cluster file) or a format whose own
  checksums prove every byte (PNG chunk CRCs, ZIP member CRCs), and content
  that was verified or strictly decoded without a contradiction. Otherwise confidence is at most **medium**.
- A photo put together from separate pieces is at most **medium**, and **low**
  unless a deleted record confirms its size.
- Content in space with no allocation information may belong to a file that
  still exists; it is never rated above medium.
- Nothing is called recovered when the space was reused (overwritten), blank
  (wiped/TRIMmed) or absent; metadata alone is "Metadata found".
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum

from recoverx.validation.status import ValidationResult, ValidationStatus


class RecoveryMethod(str, Enum):
    FAT_DELETED_ENTRY = "fat_deleted_entry"
    EXFAT_DELETED_ENTRY = "exfat_deleted_entry"
    EXT_DELETED_INODE = "ext_deleted_inode"
    CARVED_UNALLOCATED = "carved_unallocated"
    CARVED_UNMAPPED = "carved_unmapped"  # region without allocation information (also: scans before v0.4)

    @property
    def label(self) -> str:
        return {
            "fat_deleted_entry": "FAT deleted directory entry",
            "exfat_deleted_entry": "exFAT deleted entry set",
            "ext_deleted_inode": "ext deleted inode",
            "carved_unallocated": "File carving in unallocated space",
            "carved_unmapped": "File carving (no allocation map)",
        }[self.value]


class AllocationStatus(str, Enum):
    UNALLOCATED = "unallocated"  # every byte lies in free space
    PARTIALLY_REUSED = "partially_reused"  # some clusters now belong to current files
    REUSED = "reused"  # all clusters now belong to current files: overwritten
    UNKNOWN = "unknown"  # no allocation information for this region
    NOT_APPLICABLE = "not_applicable"  # no content address at all

    @property
    def label(self) -> str:
        return {"unallocated": "Unallocated (free space)", "partially_reused": "Partly reused by current files",
                "reused": "Reused by current files (overwritten)", "unknown": "Unknown (no allocation map)",
                "not_applicable": "No content address"}[self.value]


class Confidence(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    NONE = "none"


class Completeness(str, Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    UNKNOWN = "unknown"
    NONE = "none"


class RecoveryStatus(str, Enum):
    """The six customer-facing statuses of the RecoverX brief."""

    RECOVERABLE = "recoverable"
    PARTIALLY_RECOVERABLE = "partially_recoverable"
    BACKUP_AVAILABLE = "backup_available"
    METADATA_FOUND = "metadata_found"
    UNRECOVERABLE = "unrecoverable"
    NOT_SUPPORTED = "not_supported"

    @property
    def label(self) -> str:
        return {"recoverable": "Recoverable", "partially_recoverable": "Partially recoverable",
                "backup_available": "Backup available", "metadata_found": "Metadata found",
                "unrecoverable": "Unrecoverable", "not_supported": "Not supported"}[self.value]


# Formats whose own checksums cover every byte of content.
STRONG_INTEGRITY = {"png", "zip"}
KNOWN_LAYOUTS = {"fat_chain", "no_fat_chain", "extent_tree", "block_map", "single_unit"}


@dataclass
class RecoveryCandidate:
    recovery_id: str
    generated_name: str
    original_name: str | None  # only when metadata proves the whole name
    original_path: str | None
    file_type: str  # jpeg, png, pdf, zip, mp4, wav, text, unknown
    extension: str
    estimated_size: int
    storage_source: str
    byte_offset: int | None
    extents: list[tuple[int, int]]
    recovery_method: RecoveryMethod
    allocation_status: AllocationStatus
    validation_status: ValidationStatus | None
    validation_detail: str
    confidence: Confidence
    completeness: Completeness
    recovery_status: RecoveryStatus
    preview_available: bool
    failure_reason: str | None
    sha256: str | None  # only when content was reconstructed
    end_found: bool = False
    duplicate_of: str | None = None
    metadata: dict[str, object] = field(default_factory=dict)

    @property
    def has_content(self) -> bool:
        return bool(self.extents) and self.sha256 is not None

    def to_dict(self) -> dict[str, object]:
        d = asdict(self)
        for k in ("recovery_method", "allocation_status", "confidence", "completeness", "recovery_status"):
            d[k] = getattr(self, k).value
        d["validation_status"] = self.validation_status.value if self.validation_status else None
        return d


@dataclass
class Assessment:
    confidence: Confidence
    completeness: Completeness
    status: RecoveryStatus
    failure_reason: str | None


def assess(*, validation: ValidationResult | None, allocation: AllocationStatus, layout: str,
           file_type: str, end_found: bool, content_present: bool, blank: str | None = None,
           no_content_reason: str | None = None, missing_bytes: int = 0, size_confirmed: bool = False) -> Assessment:
    """Decide confidence / completeness / status from the evidence (see module docstring)."""
    status = validation.status if validation else None
    detail = validation.summary() if validation else ""
    if not content_present:
        if allocation is AllocationStatus.REUSED:
            return Assessment(Confidence.NONE, Completeness.NONE, RecoveryStatus.UNRECOVERABLE,
                              no_content_reason or "all of the file's clusters now belong to current files (overwritten)")
        return Assessment(Confidence.NONE, Completeness.NONE, RecoveryStatus.METADATA_FOUND,
                          no_content_reason or "metadata has no usable content address")
    if blank:
        return Assessment(Confidence.NONE, Completeness.NONE, RecoveryStatus.UNRECOVERABLE,
                          f"content area is {blank}: wiped, TRIMmed or never written")
    unknown_alloc = allocation is AllocationStatus.UNKNOWN
    if status is ValidationStatus.VALIDATED:
        if missing_bytes and (file_type == "text" or not end_found):
            return Assessment(Confidence.LOW, Completeness.PARTIAL, RecoveryStatus.PARTIALLY_RECOVERABLE,
                              f"{missing_bytes} bytes of the file have no readable address; the rest is valid")
        if allocation is AllocationStatus.PARTIALLY_REUSED:
            return Assessment(Confidence.LOW, Completeness.UNKNOWN, RecoveryStatus.PARTIALLY_RECOVERABLE,
                              "structure valid, but some clusters now belong to current files")
        if layout == "reassembled":  # found by a search: never better than medium, and only with the recorded size
            return Assessment(Confidence.MEDIUM if size_confirmed else Confidence.LOW, Completeness.UNKNOWN,
                              RecoveryStatus.RECOVERABLE,
                              "the photo was stored in separate pieces and RecoverX put them together; look at the "
                              "picture before you rely on it")
        proven = layout in KNOWN_LAYOUTS or file_type in STRONG_INTEGRITY
        checked = validation.verified or validation.no_damage_found
        conf = Confidence.HIGH if checked and proven and not unknown_alloc else Confidence.MEDIUM
        reasons = ["no allocation map: this may be a file that still exists"] if unknown_alloc else []
        if not validation.verified:
            reasons.append(validation.unverified or "the content was not checked completely")
        return Assessment(conf, Completeness.COMPLETE if validation.verified else Completeness.UNKNOWN,
                          RecoveryStatus.RECOVERABLE, "; ".join(reasons) or None)
    if status is ValidationStatus.PARTIALLY_VALID:
        return Assessment(Confidence.LOW, Completeness.PARTIAL, RecoveryStatus.PARTIALLY_RECOVERABLE, detail)
    if status in (ValidationStatus.INCOMPLETE, ValidationStatus.CORRUPTED):
        reason = detail
        if allocation is AllocationStatus.PARTIALLY_REUSED:
            reason = "some clusters now belong to current files (overwritten); " + detail
        return Assessment(Confidence.LOW, Completeness.PARTIAL, RecoveryStatus.PARTIALLY_RECOVERABLE, reason)
    if status in (ValidationStatus.UNSUPPORTED, None):
        return Assessment(Confidence.LOW, Completeness.UNKNOWN, RecoveryStatus.NOT_SUPPORTED,
                          detail or "no validator for this file type: content reconstructed but not verified")
    # NOT_VALIDATED (above a safety limit) / FOUND
    return Assessment(Confidence.LOW, Completeness.UNKNOWN, RecoveryStatus.PARTIALLY_RECOVERABLE,
                      detail or "content not validated")
