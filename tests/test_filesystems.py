"""FAT / exFAT / ext4 parsers, allocation maps and the metadata recovery engine on controlled images."""

from __future__ import annotations

import hashlib

import pytest

from recoverx.engines.allocation import RegionKind
from recoverx.engines.filesystem.volumes import open_layout
from recoverx.engines.recovery.deep_engine import DeepScanEngine
from recoverx.engines.recovery.logical import list_existing_files
from recoverx.engines.recovery.metadata_engine import MetadataRecoveryEngine
from recoverx.engines.recovery.model import AllocationStatus as A
from recoverx.engines.recovery.model import Confidence as C
from recoverx.engines.recovery.model import RecoveryMethod as M
from recoverx.engines.recovery.model import RecoveryStatus as S
from recoverx.sources.base import BytesSource, ExtentSource
from tools.rx_images import Ext4Image, ExfatImage, FatImage


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def quick(raw: bytes):
    src = BytesSource(raw)
    layout = open_layout(src)
    out: list = []
    stats = MetadataRecoveryEngine().scan(src, layout, out.append)
    return src, layout, out, stats


def deep(raw: bytes, **kw):
    src = BytesSource(raw)
    layout = open_layout(src)
    out: list = []
    stats = DeepScanEngine().scan(src, layout, out.append, **kw)
    return out, stats


def by_name(cands, name):
    return next(c for c in cands if c.metadata.get("name_in_metadata") == name)


# ------------------------------------------------------------------------------ ExtentSource
def test_extent_source_reads_across_extents():
    parent = BytesSource(bytes(range(100)))
    s = ExtentSource(parent, [(10, 5), (50, 5), (90, 20)])
    assert s.size == 30
    assert s.read_at(0, 30) == bytes(range(10, 15)) + bytes(range(50, 55)) + bytes(range(90, 100))
    assert s.read_at(3, 4) == bytes([13, 14, 50, 51])


# ------------------------------------------------------------------------------------- FAT
@pytest.mark.parametrize("style", ["windows", "linux"])
def test_fat32_deleted_file_recovered_with_proven_long_name(make, style):
    jpg = make["jpeg"](300, 200, seed=2)
    img = FatImage()
    img.mkdir("/DCIM")
    img.add_file("/DCIM/Birthday Party.jpg", jpg)
    img.add_file("/DCIM/KEEP.JPG", make["jpeg"](seed=3))
    img.delete("/DCIM/Birthday Party.jpg", style=style)
    src, layout, cands, stats = quick(img.raw(mbr=True))
    assert [f.path for f in list_existing_files(layout)] == ["/DCIM/KEEP.JPG"]
    (c,) = cands
    assert c.original_name == "Birthday Party.jpg" and c.original_path == "/DCIM/Birthday Party.jpg"
    assert c.recovery_method is M.FAT_DELETED_ENTRY and c.allocation_status is A.UNALLOCATED
    assert c.recovery_status is S.RECOVERABLE and c.sha256 == sha(jpg)
    assert c.confidence is C.MEDIUM  # several clusters, chain cleared: contiguous layout assumed
    assert ExtentSource(src, c.extents).read_at(0, c.estimated_size) == jpg


def test_fat_short_name_without_lfn_is_not_trusted(make):
    img = FatImage()
    img.add_file("/REPORT.PDF", make["pdf"]())
    img.delete("/REPORT.PDF")
    _, _, (c,), _ = quick(img.raw())
    assert c.original_name is None and c.metadata["name_in_metadata"] == "?EPORT.PDF"
    assert c.generated_name.startswith("REC-") and c.recovery_status is S.RECOVERABLE


def test_fat32_cleared_high_word_is_restored_from_content(make):
    jpg = make["jpeg"](seed=4)
    img = FatImage()
    img.add_file("/far away.jpg", jpg, start=70_000)  # cluster above 65535: needs the high word
    img.delete("/far away.jpg", style="windows")
    _, _, (c,), _ = quick(img.raw())
    assert c.sha256 == sha(jpg) and c.recovery_status is S.RECOVERABLE
    assert "high word" in str(c.metadata["repair"])


def test_fat_overwritten_file_is_unrecoverable(make):
    img = FatImage()
    clusters = img.add_file("/old photo.jpg", make["jpeg"](seed=5))
    img.delete("/old photo.jpg")
    img.overwrite_clusters(clusters, new_name="/NEW.BIN")
    _, _, (c,), _ = quick(img.raw())
    assert c.allocation_status is A.REUSED and c.recovery_status is S.UNRECOVERABLE
    assert c.sha256 is None and c.extents == [] and "overwritten" in c.failure_reason


def test_fat_partially_overwritten_file_is_partial(make):
    jpg = make["jpeg"](400, 300, seed=6)
    img = FatImage()
    clusters = img.add_file("/half.jpg", jpg)
    img.delete("/half.jpg")
    img.overwrite_clusters(clusters[len(clusters) // 2 :], new_name="/OTHER.BIN")
    _, _, (c,), _ = quick(img.raw())
    assert c.allocation_status is A.PARTIALLY_REUSED
    assert c.recovery_status is S.PARTIALLY_RECOVERABLE and c.confidence is C.LOW


def test_fat_fragmented_file_around_current_file_is_found_by_skipping(make):
    jpg = make["jpeg"](300, 200, seed=7)
    img = FatImage()
    n = -(-len(jpg) // img.cs)
    half = n // 2
    blocker = list(range(3 + half, 3 + half + 4))
    img.add_file("/BLOCK.BIN", b"B" * 4 * img.cs, clusters=blocker)
    img.add_file("/split.jpg", jpg, clusters=list(range(3, 3 + half)) + list(range(3 + half + 4, 3 + n + 4)))
    img.delete("/split.jpg")
    _, _, (c,), _ = quick(img.raw())
    assert c.sha256 == sha(jpg) and c.recovery_status is S.RECOVERABLE


def test_fat_deleted_folder_contents_are_found(make):
    img = FatImage()
    img.mkdir("/Trip")
    jpg = make["jpeg"](seed=8)
    img.add_file("/Trip/sunset.jpg", jpg)
    img.delete("/Trip/sunset.jpg")
    img.delete("/Trip")
    _, _, cands, stats = quick(img.raw())
    assert stats.deleted_folders == 1
    (c,) = cands
    assert c.original_path == "/Trip/sunset.jpg" and c.sha256 == sha(jpg)


def test_fat16_volume(make):
    img = FatImage(size=16 << 20, cluster_size=2048, fat_bits=16)
    png = make["png"](64, 64)
    img.add_file("/Logo Final.png", png)
    img.delete("/Logo Final.png")
    src, layout, (c,), _ = quick(img.raw(mbr=True))
    assert layout.volumes[0].kind == "FAT16"
    assert c.original_name == "Logo Final.png" and c.confidence is C.HIGH  # PNG CRCs cover every byte


def test_fat_text_file_and_empty_file(make):
    img = FatImage()
    img.add_file("/notes.txt", b"meeting notes\n" * 100)
    img.add_file("/empty.txt", b"")
    img.delete("/notes.txt")
    img.delete("/empty.txt")
    _, _, cands, _ = quick(img.raw())
    notes, empty = by_name(cands, "notes.txt"), by_name(cands, "empty.txt")
    assert notes.recovery_status is S.RECOVERABLE and notes.file_type == "text" and notes.confidence is C.MEDIUM
    assert empty.recovery_status is S.METADATA_FOUND and empty.sha256 is None


def test_fat_deleted_file_with_wrong_content_is_not_validated(make):
    img = FatImage()
    clusters = img.add_file("/photo.jpg", make["jpeg"](seed=9))
    img.delete("/photo.jpg")
    img.img[img.cluster_off(clusters[0]) : img.cluster_off(clusters[0]) + 16] = b"X" * 16  # header destroyed
    _, _, (c,), _ = quick(img.raw())
    assert c.recovery_status is S.PARTIALLY_RECOVERABLE and "does not start with a JPEG" in c.validation_detail


def test_fat_allocation_map(make):
    img = FatImage()
    img.add_file("/A.BIN", b"a" * 5000)
    layout = open_layout(BytesSource(img.raw()))
    totals = layout.allocation_map().totals()
    vol = layout.volumes[0]
    assert totals["allocated"] == (1 + 10) * vol.cluster_size  # root dir cluster + file
    assert totals["metadata"] == vol.data_offset
    assert totals["unknown"] == 0 and totals["unreadable"] == 0


def test_truncated_image_marks_unreadable_space(make):
    img = FatImage()
    raw = img.raw(mbr=True)
    layout = open_layout(BytesSource(raw[: len(raw) // 2]))
    assert layout.allocation_map().totals()["unreadable"] > 0


# ----------------------------------------------------------------------------------- exFAT
def test_exfat_contiguous_deleted_file_high_confidence(make):
    img = ExfatImage()
    img.mkdir("/Camera")
    jpg = make["jpeg"](400, 300, seed=10)
    img.add_file("/Camera/Ünïcode name.jpg", jpg)
    img.delete("/Camera/Ünïcode name.jpg")
    _, layout, (c,), _ = quick(img.raw(mbr=True))
    assert layout.volumes[0].kind == "exFAT"
    assert c.original_name == "Ünïcode name.jpg" and c.metadata["entry_set_checksum_ok"] is True
    assert c.recovery_method is M.EXFAT_DELETED_ENTRY and c.confidence is C.HIGH and c.sha256 == sha(jpg)


@pytest.mark.parametrize("clear_fat", [False, True])
def test_exfat_fragmented_deleted_file(make, clear_fat):
    img = ExfatImage()
    jpg = make["jpeg"](400, 300, seed=11)
    n = -(-len(jpg) // img.cs)
    start = img.free_run(1)[0]
    clusters = [start + 2 * i for i in range(n)]  # every other cluster
    img.add_file("/frag.jpg", jpg, clusters=clusters)
    img.delete("/frag.jpg", clear_fat=clear_fat)
    _, _, (c,), _ = quick(img.raw())
    if clear_fat:  # chain gone: the contiguous assumption reads the wrong clusters and validation says so
        assert c.metadata["layout"] == "contiguous_assumed" and c.recovery_status is not S.RECOVERABLE
    else:
        assert c.metadata["layout"] == "fat_chain" and c.sha256 == sha(jpg) and c.confidence is C.HIGH


def test_exfat_partly_overwritten_entry_set_is_not_trusted(make):
    img = ExfatImage()
    img.add_file("/secret plan.pdf", make["pdf"]())
    off = img.files["/secret plan.pdf"]["offs"][2]
    img.delete("/secret plan.pdf")
    img.img[off + 2 : off + 6] = "XY".encode("utf-16-le")  # a later write damaged the name entry
    _, _, (c,), _ = quick(img.raw())
    assert c.metadata["entry_set_checksum_ok"] is False and c.original_name is None


# ------------------------------------------------------------------------------------ ext4
def test_ext4_deletion_leaves_metadata_but_no_addresses(make):
    img = Ext4Image()
    img.mkdir("/docs")
    jpg = make["jpeg"](seed=12)
    img.add_file("/docs/scan.jpg", jpg)
    img.add_file("/docs/keep.txt", b"keep")
    img.delete("/docs/scan.jpg")
    src, layout, cands, _ = quick(img.raw())
    (c,) = cands
    assert c.recovery_method is M.EXT_DELETED_INODE and c.recovery_status is S.METADATA_FOUND
    assert c.metadata["name_in_metadata"] == "scan.jpg" and "deleted" in c.metadata["times"]
    assert "extent tree empty" in (c.failure_reason or "")
    # ...while Deep Scan still finds the content in the free blocks.
    found, _ = deep(img.raw())
    assert [x.sha256 for x in found] == [sha(jpg)] and found[0].allocation_status is A.UNALLOCATED


def test_ext4_inode_with_surviving_extents_is_recovered(make):
    img = Ext4Image()
    png = make["png"](80, 80)
    img.add_file("/orphan.png", png)
    img.delete("/orphan.png", keep_extents=True)
    _, _, (c,), _ = quick(img.raw())
    assert c.recovery_status is S.RECOVERABLE and c.sha256 == sha(png) and c.original_name == "orphan.png"


def test_ext4_encryption_feature_is_reported():
    from recoverx.engines.recovery.analysis import analyze_image

    rep = analyze_image(open_layout(BytesSource(Ext4Image(encrypt_feature=True).raw())))
    assert any("encryption" in n for n in rep.notes)


# ------------------------------------------------------------------------------- Deep Scan
def test_deep_scan_never_reports_current_files(make):
    img = FatImage()
    live = make["png"](50, 50, text="live")
    img.add_file("/live.png", live)
    gone = make["png"](60, 60, text="gone")
    img.add_file("/gone.png", gone)
    img.delete("/gone.png")
    found, stats = deep(img.raw())
    assert [c.sha256 for c in found] == [sha(gone)]
    assert found[0].original_name == "gone.png" and found[0].recovery_method is M.CARVED_UNALLOCATED
    assert stats.allocation_totals["allocated"] > 0


def test_deep_scan_without_filesystem_marks_results_unmapped(make):
    jpg = make["jpeg"](seed=13)
    found, stats = deep(b"\x00" * 8192 + jpg + b"\x00" * 8192)
    (c,) = found
    assert c.recovery_method is M.CARVED_UNMAPPED and c.allocation_status is A.UNKNOWN
    assert c.confidence is C.MEDIUM and "still exists" in c.failure_reason
    assert any("No supported filesystem" in n for n in stats.notes)


def test_deep_scan_can_exclude_unmapped_space(make):
    jpg = make["jpeg"](seed=14)
    found, _ = deep(b"\x00" * 8192 + jpg, include_unmapped=False)
    assert found == []


def test_deep_scan_region_statistics(make):
    img = FatImage()
    _, stats = deep(img.raw(), include_unmapped=False)
    s = stats.scanned_regions["unallocated"]
    assert s["bytes_read"] == stats.allocation_totals["unallocated"] and s["zero_filled"] == s["bytes_read"]
