"""Recovery feasibility from observable evidence.

No numerical recovery probability is produced: none has been validated against
controlled datasets. Instead each source gets a qualitative label plus the
concrete observations that led to it.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from enum import Enum

from recoverx.engines.filesystem.partition_analyzer import PartitionInfo
from recoverx.sources.base import ByteSource
from recoverx.utils.cancel import NEVER, CancelToken


class FeasibilityLabel(str, Enum):
    FAVORABLE = "favorable"
    POSSIBLE_WITH_LIMITATIONS = "possible_with_limitations"
    LOW = "low_feasibility"
    NOT_ACCESSIBLE = "not_technically_accessible"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"

    @property
    def label(self) -> str:
        return {
            "favorable": "Favorable conditions",
            "possible_with_limitations": "Possible with limitations",
            "low_feasibility": "Low feasibility",
            "not_technically_accessible": "Not technically accessible",
            "insufficient_evidence": "Insufficient evidence",
        }[self.value]


@dataclass
class SampleStats:
    samples: int
    zero_ratio: float  # fraction of sampled blocks that are entirely 0x00
    ff_ratio: float  # fraction entirely 0xFF (erased flash pattern)
    high_entropy_ratio: float  # fraction with > 7.9 bits/byte (encrypted or compressed)


@dataclass
class FeasibilityAssessment:
    label: FeasibilityLabel
    reasons: list[str]
    factors: dict[str, str] = field(default_factory=dict)


def _entropy(block: bytes) -> float:
    n = len(block)
    if n == 0:
        return 0.0
    return -sum((c / n) * math.log2(c / n) for c in Counter(block).values())


def sample_source(source: ByteSource, *, samples: int = 64, block: int = 64 * 1024, cancel: CancelToken = NEVER) -> SampleStats:
    """Read ``samples`` blocks spread evenly across the source."""
    size = source.size
    if size == 0:
        return SampleStats(0, 0.0, 0.0, 0.0)
    block = min(block, size)
    count = max(1, min(samples, size // block))
    step = (size - block) // max(1, count - 1) if count > 1 else 0
    zero = ff = high = 0
    for i in range(count):
        cancel.raise_if_cancelled()
        data = source.read_at(i * step, block)
        if not data.strip(b"\x00"):
            zero += 1
        elif not data.strip(b"\xff"):
            ff += 1
        elif _entropy(data) > 7.9:
            high += 1
    return SampleStats(count, zero / count, ff / count, high / count)


def assess_disk_image(size: int, partitions: PartitionInfo, stats: SampleStats, container_warning: str | None) -> FeasibilityAssessment:
    reasons: list[str] = []
    factors = {
        "Image size": f"{size:,} bytes",
        "Partition scheme": partitions.scheme,
        "File systems": ", ".join(partitions.filesystems) or "none recognised",
        "Sampled blocks": str(stats.samples),
        "Zero-filled blocks": f"{stats.zero_ratio:.0%}",
        "Erased (0xFF) blocks": f"{stats.ff_ratio:.0%}",
        "High-entropy blocks": f"{stats.high_entropy_ratio:.0%}",
    }
    reasons.append("Sampled block ratios describe a small sample of the image, not the whole medium.")
    if size == 0:
        return FeasibilityAssessment(FeasibilityLabel.INSUFFICIENT_EVIDENCE, ["The image is empty."], factors)
    if container_warning:
        return FeasibilityAssessment(
            FeasibilityLabel.NOT_ACCESSIBLE,
            [f"File is a {container_warning}. Its raw bytes are container data, not the disk. "
             "Convert it to a raw (.img/.dd) image first."],
            factors,
        )
    blank = stats.zero_ratio + stats.ff_ratio
    if blank >= 0.95:
        return FeasibilityAssessment(
            FeasibilityLabel.LOW,
            reasons + ["Almost all sampled blocks are blank (0x00 or 0xFF). This is consistent with a wiped, "
                       "TRIMmed or never-used medium; overwritten data cannot be recovered."],
            factors,
        )
    if stats.high_entropy_ratio >= 0.9 and not partitions.filesystems:
        return FeasibilityAssessment(
            FeasibilityLabel.LOW,
            reasons + ["Nearly all sampled data is high-entropy and no file system was recognised. This is "
                       "consistent with an encrypted volume; carving cannot recover encrypted content without keys."],
            factors,
        )
    if partitions.filesystems:
        reasons.append(f"Recognised file system(s): {', '.join(partitions.filesystems)}.")
    else:
        reasons.append("No file system recognised; only signature carving applies (no file names or folders).")
    reasons.append("Of files stored in pieces, only photos (JPEG) can be put together. Results can be false positives; "
                   "each one is validated.")
    if partitions.filesystems and blank < 0.5 and stats.high_entropy_ratio < 0.5:
        return FeasibilityAssessment(FeasibilityLabel.FAVORABLE, reasons + [
            "Most sampled blocks contain non-blank, non-encrypted-looking data."], factors)
    return FeasibilityAssessment(FeasibilityLabel.POSSIBLE_WITH_LIMITATIONS, reasons, factors)


def assess_android_adb() -> FeasibilityAssessment:
    """Static explanation for the standard-ADB workflow."""
    return FeasibilityAssessment(
        FeasibilityLabel.POSSIBLE_WITH_LIMITATIONS,
        [
            "Standard ADB exposes files currently present in shared storage (DCIM, Pictures, Documents, Download...).",
            "Recently deleted files that Android (\"Recently deleted\", about 30 days) or an app's recycle bin still "
            "keeps in shared storage can be found and recovered with their original names (Recently deleted tab).",
            "Permanently deleted files in internal storage are NOT accessible: modern Android uses file-based "
            "encryption and ADB provides no raw access to flash blocks.",
            "App-private data (/data/data, Android/data on Android 11+) is sandboxed and not exported.",
            "Alternatives: owner-provided backups, cloud exports by the owner, or an SD card image.",
        ],
        {"Access method": "Android Debug Bridge (authorized USB debugging)", "Root assumed": "No"},
    )
