"""Proof of concept, step by step, on files you can inspect yourself.

    .venv\\Scripts\\python.exe -m tools.poc_deleted_recovery [output-folder]

Creates a controlled, unencrypted FAT32 disk image with developer-owned test
files, deletes one of them the way Windows does, and shows that:

1. the file exists in the image before deletion;
2. the deletion removed it from the directory ("register");
3. normal file enumeration no longer lists it;
4. its bytes are still in the image (residual content);
5. Quick Scan (metadata) and Deep Scan (unallocated space) both identify it;
6. it is exported to a separate folder;
7. the exported file's SHA-256 equals the original's.

Then it repeats the deletion with the clusters overwritten, to show the honest
negative result. All files are written below the output folder (default: a new
folder in %TEMP%). The disk images are opened read-only by the engines.
"""

from __future__ import annotations

import hashlib
import io
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw

from recoverx.engines.filesystem.volumes import open_layout
from recoverx.engines.recovery.deep_engine import DeepScanEngine
from recoverx.engines.recovery.logical import list_existing_files
from recoverx.engines.recovery.metadata_engine import MetadataRecoveryEngine
from recoverx.sources.base import ExtentSource
from recoverx.sources.disk_image import DiskImageSource
from recoverx.utils.paths import create_unique_dir, open_new_file
from tools.rx_images import FatImage


def test_photo() -> bytes:
    img = Image.new("RGB", (800, 600), (30, 90, 160))
    d = ImageDraw.Draw(img)
    for i in range(0, 800, 40):
        d.line([(i, 0), (800 - i, 600)], fill=(240, 200, 60), width=3)
    d.rectangle([250, 220, 550, 380], fill=(250, 250, 250))
    d.text((290, 290), "RecoverX PoC test photo", fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return buf.getvalue()


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def step(n: int | str, text: str, ok: bool) -> bool:
    print(f"  [{'PASS' if ok else 'FAIL'}] {n}. {text}")
    return ok


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else Path(tempfile.gettempdir())
    out = create_unique_dir(root, f"RecoverX_PoC_{datetime.now():%Y%m%d_%H%M%S}")
    images, recovered = out / "images", out / "recovered"
    images.mkdir()
    recovered.mkdir()
    photo = test_photo()
    (out / "original_test_photo.jpg").write_bytes(photo)
    print(f"RecoverX proof of concept\n  output folder: {out}\n  test photo: {len(photo):,} bytes, SHA-256 {sha(photo)}\n")

    img = FatImage(size=48 << 20)
    img.mkdir("/DCIM")
    img.add_file("/DCIM/Holiday 2026.jpg", photo)
    img.add_file("/DCIM/STILL_HERE.TXT", b"this file is not deleted\n")
    before = img.save(images / "1_before_delete.img", mbr=True)
    results = []
    print("Positive case - deleted file, space not reused")
    with DiskImageSource(before) as src:
        files = {f.path: f for f in list_existing_files(open_layout(src))}
        f = files.get("/DCIM/Holiday 2026.jpg")
        results.append(step(1, f"file listed before deletion: {sorted(files)}", f is not None and
                            sha(ExtentSource(src, list(f.extents)).read_at(0, f.size)) == sha(photo)))
    img.delete("/DCIM/Holiday 2026.jpg", style="windows")
    after = img.save(images / "2_after_delete.img", mbr=True)
    image_hash = sha(after.read_bytes())
    entry_off = img.dirs["/DCIM"].cluster
    raw = after.read_bytes()
    results.append(step(2, "directory entry marked deleted (first byte 0xE5, FAT chain freed)",
                        b"\xe5" in raw[(1 << 20) + img.cluster_off(entry_off) : (1 << 20) + img.cluster_off(entry_off) + 512]))
    with DiskImageSource(after) as src:
        layout = open_layout(src)
        listed = [x.path for x in list_existing_files(layout)]
        results.append(step(3, f"normal enumeration now lists only {listed}", "/DCIM/Holiday 2026.jpg" not in listed))
        at = raw.find(photo)
        results.append(step(4, f"residual content still in the image at byte offset {at:,}", at > 0))
        quick: list = []
        MetadataRecoveryEngine().scan(src, layout, quick.append, source_label=after.name)
        deep: list = []
        DeepScanEngine().scan(src, layout, deep.append, source_label=after.name)
        for c in quick + deep:
            print(f"       {c.recovery_id}  {c.recovery_method.label:36} name={c.original_name!r:24} "
                  f"status={c.recovery_status.label}  confidence={c.confidence.value}  "
                  f"allocation={c.allocation_status.value}  offset={c.byte_offset}")
        results.append(step(5, "Quick Scan and Deep Scan each identify exactly the deleted photo",
                            len(quick) == 1 and len(deep) == 1 and quick[0].sha256 == deep[0].sha256 == sha(photo)))
        written = []
        for tag, c in (("quick", quick[0]), ("deep", deep[0])):
            data = ExtentSource(src, c.extents).read_at(0, c.estimated_size)
            path, fh = open_new_file(recovered, f"{tag}_{c.original_name or c.generated_name}")
            with fh:
                fh.write(data)
            written.append(path)
        results.append(step(6, f"exported to a separate folder: {[p.name for p in written]}", all(p.exists() for p in written)))
        results.append(step(7, "SHA-256 of every exported file equals the original test photo",
                            all(sha(p.read_bytes()) == sha(photo) for p in written)))
    results.append(step("*", "source image unchanged (read-only)", sha(after.read_bytes()) == image_hash))

    print("\nNegative case - the freed clusters were reused by a new file")
    neg = FatImage(size=48 << 20)
    clusters = neg.add_file("/old.jpg", photo)
    neg.delete("/old.jpg", style="windows")
    neg.overwrite_clusters(clusters, new_name="/NEW.DAT")
    over = neg.save(images / "3_overwritten.img")
    with DiskImageSource(over) as src:
        layout = open_layout(src)
        quick, deep = [], []
        MetadataRecoveryEngine().scan(src, layout, quick.append)
        DeepScanEngine().scan(src, layout, deep.append)
        c = quick[0]
        print(f"       {c.recovery_id}  status={c.recovery_status.label}  reason: {c.failure_reason}")
        results.append(step("N", "overwritten file reported Unrecoverable, nothing carved, nothing exported",
                            c.recovery_status.value == "unrecoverable" and not c.has_content and deep == []))
    ok = all(results)
    print(f"\n{'ALL CHECKS PASSED' if ok else 'SOME CHECKS FAILED'} - files in {out}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
