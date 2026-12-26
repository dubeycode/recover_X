"""Repeatable performance baseline of the recovery engine.

    python -m tools.benchmark_baseline                 all cases, results as a table
    python -m tools.benchmark_baseline --json out.json also write machine-readable results
    python -m tools.benchmark_baseline --case deep     one case

Every case runs in its own process, one after another, so peak memory belongs to
that case and cases do not compete for the CPU. All data is synthetic and built
from fixed seeds. The large-volume cases use a virtual source (only the FAT or
bitmap has real bytes), so no multi-gigabyte file is written.

A native (Rust/C++) replacement must be measured with the same cases on the same
machine before any speed-up is claimed (docs/22-performance-benchmarks.md).
"""

from __future__ import annotations

import argparse
import ctypes
import io
import json
import os
import platform
import random
import statistics
import struct
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from recoverx.sources.base import ByteSource

ROOT = Path(__file__).resolve().parents[1]
MiB = 1 << 20
GiB = 1 << 30


def peak_rss() -> int:
    """Peak working set of this process in bytes (0 where the platform call is missing)."""
    if sys.platform != "win32":
        import resource

        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024

    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_uint32), ("faults", ctypes.c_uint32)] + [
            (n, ctypes.c_size_t) for n in ("peak", "ws", "qpp", "qp", "qnpp", "qnp", "pagefile", "peak_pagefile")]

    c = Counters()
    c.cb = ctypes.sizeof(c)
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    fn = kernel.K32GetProcessMemoryInfo
    fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
    return c.peak if fn(kernel.GetCurrentProcess(), ctypes.byref(c), c.cb) else 0


def timed(fn: Callable[[], object], repeat: int = 3) -> tuple[float, object]:
    """Median wall time of ``repeat`` runs and the last result."""
    times, result = [], None
    for _ in range(repeat):
        t = time.perf_counter()
        result = fn()
        times.append(time.perf_counter() - t)
    return statistics.median(times), result


# ------------------------------------------------------------------ test data
def noise(size: int, seed: int = 0) -> bytes:
    """Reproducible random bytes (``randbytes`` refuses 256 MiB in one call)."""
    rnd = random.Random(seed)
    return b"".join(rnd.randbytes(min(16 * MiB, size - i)) for i in range(0, size, 16 * MiB))


def photo(seed: int, w: int = 1280, h: int = 960) -> bytes:
    from PIL import Image

    noise = Image.frombytes("RGB", (w // 8, h // 8), random.Random(seed).randbytes(w // 8 * (h // 8) * 3))
    buf = io.BytesIO()
    noise.resize((w, h), Image.Resampling.BICUBIC).save(buf, "JPEG", quality=88)
    return buf.getvalue()


def card(size: int = 256 * MiB, photos: int = 100, junk: int = 32 * MiB) -> bytes:
    """FAT32 card: ``photos`` photos, every second one deleted, plus random bytes in free space."""
    from tools.rx_images import FatImage

    img = FatImage(size=size, cluster_size=2048)
    img.mkdir("/DCIM")
    pos = 100
    for i in range(photos):
        pos = img.add_file(f"/DCIM/IMG{i:05d}.JPG", photo(i), start=pos)[-1] + 1
    for i in range(0, photos, 2):
        img.delete(f"/DCIM/IMG{i:05d}.JPG")
    start = img.cluster_off(pos + 1000)
    img.img[start : start + junk] = noise(junk, 1)
    return img.raw()


@contextmanager
def card_image() -> Iterator[ByteSource]:
    """The card as an image file, built by another process so its memory is not counted here.

    The file is in the operating system's cache: the timings measure the engine, not the disk."""
    from recoverx.sources.disk_image import DiskImageSource

    with tempfile.TemporaryDirectory(prefix="rx_bench_") as tmp:
        path = Path(tmp) / "card.img"
        subprocess.run([sys.executable, "-c", "import sys; from pathlib import Path; "
                        "from tools.benchmark_baseline import card; Path(sys.argv[1]).write_bytes(card())", str(path)],
                       cwd=ROOT, check=True)
        with DiskImageSource(path) as src:
            yield src


class VirtualFat32:
    """A large FAT32 volume of which only the boot sector and the FAT have real bytes."""

    def __new__(cls, size: int, cluster: int):
        from recoverx.sources.base import ByteSource

        spc, total = cluster // 512, size // 512
        clusters = total // spc
        fat_sectors = -(-(clusters + 2) * 4 // 512)
        boot = bytearray(512)
        struct.pack_into("<HBHBHHBHHHII", boot, 11, 512, spc, 32, 2, 0, 0, 0xF8, 0, 63, 255, 0, total)
        struct.pack_into("<IHHI", boot, 36, fat_sectors, 0, 0, 2)
        boot[82:90], boot[510:512] = b"FAT32   ", b"\x55\xaa"
        # Alternating runs of 64 used and 64 free clusters: a realistically fragmented free list.
        run = struct.pack("<64I", *([0x0FFFFFFF] * 64)) + bytes(256)
        fat = (run * (fat_sectors * 512 // len(run) + 1))[: fat_sectors * 512]

        class Source(ByteSource):
            @property
            def size(self) -> int:
                return size

            def read_at(self, offset: int, length: int) -> bytes:
                length = max(0, min(length, size - offset))
                out = bytearray(length)
                for base, data in ((0, bytes(boot)), (32 * 512, fat)):
                    a, b = max(offset, base), min(offset + length, base + len(data))
                    if a < b:
                        out[a - offset : b - offset] = data[a - base : b - base]
                return bytes(out)

        return Source()


# ---------------------------------------------------------------------- cases
def case_hash() -> dict:
    from recoverx.sources.base import BytesSource
    from recoverx.utils.hashing import sha256_source

    src = BytesSource(noise(256 * MiB))
    t, _ = timed(lambda: sha256_source(src))
    return {"seconds": t, "MiB_per_s": 256 / t}


def case_signature() -> dict:
    """Header search only: random bytes and zero-filled bytes, no candidates."""
    from recoverx.engines.carving.carver import SignatureCarver
    from recoverx.sources.base import BytesSource

    out = {}
    for name, data in (("random", noise(256 * MiB)), ("zero", bytes(256 * MiB))):
        src = BytesSource(data)
        t, _ = timed(lambda: SignatureCarver().carve(src, lambda c: None))
        out[f"{name}_MiB_per_s"] = 256 / t
    return out


def case_quick() -> dict:
    from recoverx.engines.filesystem.volumes import open_layout
    from recoverx.engines.recovery.metadata_engine import MetadataRecoveryEngine

    def run():
        found = []
        MetadataRecoveryEngine().scan(src, open_layout(src), found.append)
        return found

    with card_image() as src:
        t, found = timed(run)
    return {"seconds": t, "candidates": len(found), "candidates_per_s": len(found) / t,
            "recoverable": sum(c.recovery_status.value == "recoverable" for c in found)}


def case_deep() -> dict:
    from recoverx.engines.filesystem.volumes import open_layout
    from recoverx.engines.recovery.deep_engine import DeepScanEngine

    first: list[float] = []

    def run():
        t0 = time.perf_counter()
        found = []

        def deliver(c) -> None:
            if not found:
                first.append(time.perf_counter() - t0)
            found.append(c)

        stats = DeepScanEngine().scan(src, open_layout(src), deliver)
        return found, stats

    with card_image() as src:
        t, (found, stats) = timed(run)
    return {"seconds": t, "MiB_scanned": stats.bytes_scanned / MiB, "MiB_per_s": stats.bytes_scanned / MiB / t,
            "first_result_s": statistics.median(first), "candidates": len(found),
            "recoverable": sum(c.recovery_status.value == "recoverable" for c in found)}


def case_validate() -> dict:
    """Full JPEG decode, the most expensive step per candidate."""
    from recoverx.engines.carving.carver import CarveSettings
    from recoverx.engines.recovery.content import check_content
    from recoverx.sources.base import BytesSource

    data = photo(5, 4000, 3000)
    t, _ = timed(lambda: check_content(BytesSource(data), extension_hint="jpg", settings=CarveSettings()), repeat=5)
    return {"photo_MiB": len(data) / MiB, "seconds_per_12MP_photo": t}


def case_allocation() -> dict:
    """Opening a large card and building its allocation map; no content is read."""
    from recoverx.engines.filesystem.volumes import open_layout

    out: dict[str, float] = {}
    for label, size, cluster in (("64GiB_32K", 64 * GiB, 32768), ("32GiB_4K", 32 * GiB, 4096)):
        src = VirtualFat32(size, cluster)
        t_open, layout = timed(lambda: open_layout(src), repeat=1)
        t_map, amap = timed(layout.allocation_map, repeat=1)
        t_desc, _ = timed(lambda: layout.volumes[0].describe(), repeat=1)
        out.update({f"{label}_clusters": layout.volumes[0].cluster_count, f"{label}_open_s": t_open,
                    f"{label}_map_s": t_map, f"{label}_free_count_s": t_desc, f"{label}_regions": len(amap.regions)})
    return out


def case_truncated() -> dict:
    """Worst case for carving: headers whose end is missing make each candidate run to its size limit."""
    from recoverx.engines.carving.carver import SignatureCarver
    from recoverx.sources.base import BytesSource

    size = 128 * MiB
    out = {}
    for n in (1, 4, 16):
        data = bytearray(size)
        for i in range(n):
            box = struct.pack(">I4s4sI4s", 20, b"ftyp", b"isom", 512, b"isom") + struct.pack(">I4s", 0x7FFFFFFF, b"mdat")
            data[i * MiB : i * MiB + len(box)] = box
        src = BytesSource(bytes(data))
        out[f"{n}_truncated_mp4_s"], _ = timed(lambda: SignatureCarver().carve(src, lambda c: None))
    return out


def case_cancel() -> dict:
    """Delay between cancel() and the engine returning during a signature scan."""
    import threading

    from recoverx.core.errors import OperationCancelled
    from recoverx.engines.carving.carver import SignatureCarver
    from recoverx.sources.base import BytesSource
    from recoverx.utils.cancel import CancelToken

    src = BytesSource(noise(256 * MiB))
    delays = []
    for i in range(5):
        token, at = CancelToken(), []
        timer = threading.Timer(0.03 + 0.01 * i, lambda: (at.append(time.perf_counter()), token.cancel()))
        timer.start()
        try:
            SignatureCarver().carve(src, lambda c: None, cancel=token)
        except OperationCancelled:
            delays.append(time.perf_counter() - at[0])
        timer.join()
    return {"runs": len(delays), "max_latency_ms": max(delays) * 1000 if delays else -1}


def case_results_page() -> dict:
    """Time the UI thread is blocked while the Results page lists a scan."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        os.environ["RECOVERX_DATA_DIR"] = tmp
        from PySide6.QtWidgets import QApplication

        from recoverx.core.config import AppConfig
        from recoverx.ui.context import AppContext
        from recoverx.ui.pages.results import ResultsPage

        app = QApplication([])
        cfg = AppConfig()
        cfg.ensure_dirs()
        ctx = AppContext(cfg)
        case = ctx.cases.create_case(customer_reference="bench", device_reference="", authorized_by="bench",
                                     authorization_scope="synthetic", owner_authorization_confirmed=True)
        out = {}
        for n in (1000, 10000):
            with ctx.repo.transaction() as c:
                src = c.execute("INSERT INTO sources(case_id, source_type, source_path, source_size, created_at) "
                                "VALUES (?, 'disk_image', 'x.img', 1, 'now')", (case.id,)).lastrowid
                scan = c.execute("INSERT INTO scans(case_id, source_id, scan_type, engine_version, status, started_at) "
                                 "VALUES (?, ?, 'deep_scan', 'bench', 'completed', '2026-01-01T00:00:00')",
                                 (case.id, src)).lastrowid
                c.executemany(
                    "INSERT INTO findings(scan_id, filename, extension, file_type, source_offset, file_size, "
                    "validation_status, end_marker_found, content_hash, created_at, recovery_status) "
                    "VALUES (?, ?, 'jpg', 'jpeg', ?, 1000, 'validated', 1, 'h', 'now', 'recoverable')",
                    [(scan, f"f{i}.jpg", i) for i in range(n)])
            ctx.active_case = case
            page = ResultsPage(ctx)
            page.show_scan(scan)
            out[f"{n}_rows_blocked_s"], _ = timed(page.refresh, repeat=1)
            app.processEvents()
        return out


CASES: dict[str, Callable[[], dict]] = {
    "hash": case_hash, "signature": case_signature, "quick": case_quick, "deep": case_deep, "validate": case_validate,
    "allocation": case_allocation, "truncated": case_truncated, "cancel": case_cancel, "results": case_results_page,
}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--case", choices=CASES, action="append")
    ap.add_argument("--json", type=Path)
    ap.add_argument("--child", choices=CASES, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.child:
        result = CASES[args.child]()
        print(json.dumps({**result, "peak_rss_MiB": peak_rss() / MiB}))
        return 0
    results: dict[str, object] = {"_environment": {
        "python": platform.python_version(), "os": platform.platform(), "cpu": platform.processor(),
        "logical_cpus": os.cpu_count()}}
    failed = False
    for name in args.case or list(CASES):
        t = time.perf_counter()
        cp = subprocess.run([sys.executable, "-m", "tools.benchmark_baseline", "--child", name], cwd=ROOT,
                            capture_output=True, text=True)
        if cp.returncode:
            failed = True
            print(f"{name}: FAILED\n{cp.stderr}", file=sys.stderr)
            continue
        data = json.loads(cp.stdout.strip().splitlines()[-1])
        results[name] = data
        print(f"{name} ({time.perf_counter() - t:.1f}s with setup)")
        for k, v in data.items():
            print(f"    {k:32} {v:,.3f}" if isinstance(v, float) else f"    {k:32} {v:,}")
    if args.json:
        args.json.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
