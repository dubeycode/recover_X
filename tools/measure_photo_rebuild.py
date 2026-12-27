"""Measure how many split photos are put together again, and how many wrongly (docs/22-performance-benchmarks.md).

    python -m tools.measure_photo_rebuild
    python -m tools.measure_photo_rebuild --program --photos 8 --cluster 4096

Run it alone: the searches have a time limit, so a busy PC finds less. Each case is free
space with the pieces of several generated photos of the "same camera" (same size and code tables)
between other data. A photo counts as "wrong" when something was returned that is not the original, byte for byte.
"""

from __future__ import annotations

import argparse
import io
import os
import random
import tempfile
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from recoverx.engines.recovery.jpeg_rebuild import RebuildJob, RebuildResult, rebuild_jpeg
from recoverx.engines.recovery.photo_rebuild import program_status, run_program
from recoverx.sources.disk_image import DiskImageSource

KINDS = {"baseline": {}, "restart markers": {"restart_marker_rows": 1},
         "4:4:4, own tables": {"subsampling": 0, "optimize": True}}
#: how the photos lie on the card: name -> pieces per photo, are the pieces mixed, is a piece missing
LAYOUTS = {"2 pieces": (2, False, False), "3 pieces": (3, False, False), "4 pieces, mixed order": (4, True, False),
           "a piece overwritten": (3, False, True), "overwritten by a photo": (3, False, True),
           "burst, 2 pieces": (2, False, False), "burst, 3 pieces": (3, False, False)}


def photo(seed: int, options: dict, size: tuple[int, int] = (1600, 1200), scene: int | None = None) -> bytes:
    """Sky, hills, objects and grain: smooth and detailed areas as in a real photo. ``scene``: photos of a burst have the
    same scene, moved by a few pixels, and their own grain."""
    rnd = random.Random(seed if scene is None else f"scene {scene}")
    colour = lambda: tuple(rnd.randrange(30, 230) for _ in range(3))  # noqa: E731
    sky = Image.new("RGB", (1, 2))
    sky.putpixel((0, 0), colour())
    sky.putpixel((0, 1), colour())
    im = sky.resize(size, Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(im)
    for level in range(4):
        y = size[1] * (level + 2) // 6
        points = [(x, y + rnd.randrange(-80, 80)) for x in range(0, size[0] + 100, 100)]
        draw.polygon([*points, (size[0] + 100, size[1]), (0, size[1])], fill=colour())
    for _ in range(25):
        x, y, r = rnd.randrange(size[0]), rnd.randrange(size[1] // 3, size[1]), rnd.randrange(10, 120)
        (draw.ellipse if rnd.random() < 0.5 else draw.rectangle)((x, y, x + r, y + r * 2), fill=colour())
    strength = rnd.uniform(0.05, 0.2)
    if scene is not None:
        rnd = random.Random(seed)
        im = im.transform(size, Image.Transform.AFFINE, (1, 0, rnd.randrange(-6, 7), 0, 1, rnd.randrange(-6, 7)))
    im = im.filter(ImageFilter.GaussianBlur(1.5))
    grain = Image.frombytes("L", size, rnd.randbytes(size[0] * size[1])).filter(ImageFilter.GaussianBlur(0.7))
    out = io.BytesIO()
    Image.blend(im, Image.merge("RGB", (grain,) * 3), strength).save(out, "JPEG", quality=90, **options)
    return out.getvalue()


def card(seed: int, options: dict, cluster: int, photos: int, pieces: int, mixed: bool, lost: bool,
         by_photo: bool = False, burst: bool = False) -> tuple[bytes, list[tuple[int, bytes]]]:
    """Free space and, for each photo, where its header is and what it was."""
    rnd = random.Random(seed)
    originals = [photo(seed * 100 + i, options, scene=seed if burst else None) for i in range(photos)]
    parts: list[tuple[int, int, bytes]] = []  # photo, number of the piece, content
    for i, data in enumerate(originals):
        clusters = [data[k : k + cluster] for k in range(0, len(data), cluster)]
        clusters[-1] = clusters[-1].ljust(cluster, b"\0")
        cuts = sorted(rnd.sample(range(1, len(clusters)), min(pieces, len(clusters)) - 1))
        for n, (a, b) in enumerate(zip([0, *cuts], [*cuts, len(clusters)])):
            block = b"".join(clusters[a:b])
            if lost and n == 1:
                new = photo(seed * 100 + 50 + i, options)  # of the same camera
                block = (new[cluster:] * 9)[: len(block)] if by_photo else rnd.randbytes(len(block))
            parts.append((i, n, block))
    if mixed:
        rnd.shuffle(parts)
    else:  # written in turns: piece 1 of every photo, then piece 2 of every photo, ...
        parts.sort(key=lambda p: (p[1], rnd.random()))
    space, headers = bytearray(), {}
    for i, n, block in parts:
        fill = rnd.choice((b"", bytes(cluster * 2), rnd.randbytes(cluster), b"some text in a file. " * (cluster // 21 + 1)))
        space += fill[: len(fill) // cluster * cluster]
        if n == 0:
            headers[i] = len(space)
        space += block
    return bytes(space), [(headers[i], originals[i]) for i in range(photos)]


def compiled(job: RebuildJob, space: bytes) -> RebuildResult:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "card.img")
        path.write_bytes(space)
        with DiskImageSource(path) as source:
            result = run_program(source, job)
    if result is None:
        raise SystemExit(f"rx_rebuild gave no answer: {program_status()}")
    return result


def measure(job: tuple[str, str, int, int, int, float, bool]) -> tuple[str, str, Counter, float, float]:
    kind, layout, seed, cluster, photos, seconds, program = job
    pieces, mixed, lost = LAYOUTS[layout]
    space, wanted = card(seed, KINDS[kind], cluster, photos, pieces, mixed, lost, "by a photo" in layout, "burst" in layout)
    result, worst, used = Counter(), 0.0, 0.0
    for header, original in wanted:
        search = RebuildJob(cluster, header, [(0, len(space))], 0, seconds)
        begin = time.perf_counter()
        r = compiled(search, space) if program else rebuild_jpeg(search, lambda offset, n: space[offset : offset + n])
        took = time.perf_counter() - begin
        worst, used = max(worst, took), used + took
        if r.outcome == "rebuilt":
            same = b"".join(space[o : o + n] for o, n in r.pieces) == original
            result[("right" if same else "WRONG") + (" (time up)" if r.message else "")] += 1
        else:
            result[r.outcome] += 1
    return kind, layout, result, used, worst


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--photos", type=int, default=5, help="photos per card")
    ap.add_argument("--cards", type=int, default=2, help="cards per row of the table")
    ap.add_argument("--cluster", type=int, default=32768)
    ap.add_argument("--seconds", type=float, default=20.0, help="time limit per photo")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--program", action="store_true", help="use the compiled program, not the Python version")
    a = ap.parse_args()
    if a.program and program_status() != "compiled program":
        raise SystemExit(program_status())
    jobs = [(k, name, a.seed + n, a.cluster, a.photos, a.seconds, a.program)
            for k in KINDS for name in LAYOUTS for n in range(a.cards)]
    rows: dict[tuple[str, str], tuple[Counter, list[float]]] = {}
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 2) // 2)) as pool:
        for kind, layout, result, used, worst in pool.map(measure, jobs):
            row = rows.setdefault((kind, layout), (Counter(), [0.0, 0.0]))
            row[0].update(result)
            row[1][0] += used
            row[1][1] = max(row[1][1], worst)
    print(f"clusters of {a.cluster} bytes\n{'JPEG kind':<20}{'layout':<24}{'result':<52}{'s/photo':>8}{'worst':>7}")
    for (kind, layout), (result, (used, worst)) in rows.items():
        text = ", ".join(f"{k} {v}" for k, v in sorted(result.items()))
        print(f"{kind:<20}{layout:<24}{text:<52}{used / result.total():>8.1f}{worst:>7.1f}")


if __name__ == "__main__":
    main()
