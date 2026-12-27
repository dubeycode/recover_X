"""Recovery modes and Device Analysis.

Device Analysis answers, before any scan: *what can this source technically
give us, and what can it not?* Every capability is stated with the reason, so
nothing is implied that the source does not support.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from recoverx.engines.allocation import RegionKind
from recoverx.engines.filesystem.ext4 import Ext4Volume
from recoverx.engines.filesystem.volumes import SourceLayout


class RecoveryMode(str, Enum):
    QUICK_SCAN = "quick_scan"
    DEEP_SCAN = "deep_scan"
    BACKUP_RECOVERY = "backup_recovery"
    DEVICE_ANALYSIS = "device_analysis"


MODES: dict[RecoveryMode, dict[str, str]] = {
    RecoveryMode.QUICK_SCAN: {
        "title": "Quick Scan",
        "reads": "Filesystem metadata of the image: FAT directory entries, exFAT entry sets, ext inodes and directory "
                 "slack. Deleted records are checked against the allocation table/bitmap and their content validated.",
        "not": "Does not carve; finds nothing whose metadata is gone. Does not list current files as results.",
    },
    RecoveryMode.DEEP_SCAN: {
        "title": "Deep Scan",
        "reads": "Raw bytes of unallocated space (and, optionally, space without allocation information), searched "
                 "for JPEG, PNG, PDF, ZIP/Office, MP4/MOV and WAV structures; every hit is structure-walked and "
                 "validated.",
        "not": "Puts split photos (JPEG) together, but no other split files; does not read allocated clusters, so "
               "current files are not reported.",
    },
    RecoveryMode.BACKUP_RECOVERY: {
        "title": "Backup Recovery",
        "reads": "Copies that still exist as files: Android 'Recently deleted' (.trashed-*) and app recycle bins over "
                 "ADB (Android page). Owner-provided backup archives are not parsed yet.",
        "not": "Not raw recovery: these copies are found by logical file discovery.",
    },
    RecoveryMode.DEVICE_ANALYSIS: {
        "title": "Device Analysis",
        "reads": "Partition table, filesystem identification, allocation statistics, encryption indicators, "
                 "device properties.",
        "not": "Recovers nothing; explains which methods apply and why others do not.",
    },
}


@dataclass
class Capability:
    method: str
    available: bool
    detail: str


@dataclass
class AnalysisReport:
    source_kind: str
    facts: dict[str, str] = field(default_factory=dict)
    capabilities: list[Capability] = field(default_factory=list)
    volumes: list[dict[str, object]] = field(default_factory=list)
    allocation: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def analyze_image(layout: SourceLayout) -> AnalysisReport:
    rep = AnalysisReport("disk_image")
    rep.facts["Partition scheme"] = layout.partitions.scheme
    rep.facts["Image size"] = f"{layout.source_size:,} bytes"
    amap = layout.allocation_map()
    rep.allocation = amap.totals()
    for slot in layout.slots:
        if slot.volume is not None:
            rep.volumes.append({"label": slot.label, **slot.volume.describe(), "notes": slot.volume.notes})
        else:
            rep.volumes.append({"label": slot.label, "filesystem": slot.filesystem, "not_parsed": slot.reason})
    parsed = layout.volumes
    names = ", ".join(sorted({v.kind for v in parsed})) or "none"
    rep.capabilities.append(Capability(
        "Quick Scan (filesystem metadata recovery)", bool(parsed),
        f"Deleted-record analysis available for: {names}." if parsed else
        "No supported filesystem (FAT12/16/32, exFAT, ext2/3/4) was found, so there are no deleted records to read."))
    unalloc = rep.allocation[RegionKind.UNALLOCATED.value]
    unknown = rep.allocation[RegionKind.UNKNOWN.value]
    rep.capabilities.append(Capability(
        "Deep Scan of unallocated space", unalloc > 0,
        f"{unalloc:,} bytes of free space can be carved; allocated clusters are skipped." if unalloc else
        "No unallocated space identified."))
    rep.capabilities.append(Capability(
        "Deep Scan of space without allocation information", unknown > 0,
        f"{unknown:,} bytes can be carved, but results there may be files that still exist." if unknown else
        "All space is covered by parsed filesystems."))
    if rep.allocation[RegionKind.UNREADABLE.value]:
        rep.notes.append("A partition extends beyond the end of the image: the image is truncated; that part cannot "
                         "be analysed.")
    for v in parsed:
        if isinstance(v, Ext4Volume):
            rep.notes.append("ext4 normally clears a deleted file's size and block addresses: Quick Scan can show "
                             "names and times, content usually only via Deep Scan.")
            if v.encrypted_fs:
                rep.notes.append("This ext4 filesystem has file-based encryption enabled: encrypted files' content "
                                 "cannot be interpreted without the owner's keys; RecoverX does not bypass it.")
    rep.capabilities.append(Capability(
        "Split photos (JPEG)", bool(parsed), "Quick Scan and Deep Scan look for the pieces in free space nearby. Other "
        "split files, and photos with an overwritten piece, cannot be put together."
        if parsed else "Needs a readable FAT, exFAT or ext filesystem that says which clusters are free."))
    return rep


ANDROID_LIMITS = [
    ("File-based encryption", "Since Android 10 every user file is encrypted with its own key, unlocked only on the "
                              "running, unlocked phone. Raw blocks of deleted files are ciphertext without the key."),
    ("TRIM / discard and flash garbage collection", "Freed blocks are reported to the flash controller, which erases "
                                                     "them in the background; deleted data physically disappears."),
    ("Restricted block-device access", "ADB runs as an unprivileged 'shell' user; /dev/block is not readable without "
                                       "root, and rooting requires an unlocked bootloader."),
    ("Locked bootloader", "Unlocking the bootloader wipes user data by design; RecoverX never suggests it as a "
                          "recovery step."),
    ("Scoped storage and SELinux", "Apps' private data (/data/data, Android/data) is not readable over ADB."),
    ("MTP / ADB are file-level protocols", "They expose files that currently exist, never deleted blocks or raw "
                                           "storage."),
]


def analyze_android(device: dict[str, str] | None = None) -> AnalysisReport:
    rep = AnalysisReport("android_adb")
    if device:
        rep.facts.update({k: v for k, v in device.items() if v})
    caps = rep.capabilities
    caps.append(Capability("Logical export of shared storage (DCIM, Pictures, Download...)", True,
                           "Files that currently exist, copied read-only with adb pull."))
    caps.append(Capability("Backup Recovery: Android 'Recently deleted' and app recycle bins", True,
                           "Copies that Android or an app still keeps as files (about 30 days)."))
    caps.append(Capability("Quick Scan of internal storage metadata", False,
                           "Needs raw access to the data partition, which ADB does not give."))
    caps.append(Capability("Deep Scan of internal storage", False,
                           "No physical acquisition over USB; even with it, file-based encryption and TRIM make "
                           "deleted content unreadable."))
    caps.append(Capability("Removable SD card", True,
                           "If the phone has an SD card, image it with a card reader and use Quick/Deep Scan on the "
                           "image (unencrypted cards only)."))
    rep.notes = [f"{title}: {text}" for title, text in ANDROID_LIMITS]
    return rep
