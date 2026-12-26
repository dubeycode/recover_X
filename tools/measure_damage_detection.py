"""Measure how reliably damage inside a JPEG is noticed (docs/22-performance-benchmarks.md).

    python -m tools.measure_damage_detection

Generated photos get a piece overwritten with zeros, random bytes or data of another photo - what happens on a card
when clusters are reused. Also counts undamaged photos that are wrongly called damaged. Takes a few seconds.
"""

from __future__ import annotations

import io
import os
import random
from concurrent.futures import ProcessPoolExecutor

from PIL import Image, ImageFilter

from recoverx.validation.jpeg_strict import check_jpeg

KINDS = {"baseline": {}, "restart markers": {"restart_marker_rows": 1}, "progressive": {"progressive": True}}
FILLS = ("zeros", "random", "other photo", "undamaged")


def photo(seed: int, options: dict) -> bytes:
    rnd, size = random.Random(seed), (800, 600)
    base = Image.frombytes("RGB", (24, 18), rnd.randbytes(24 * 18 * 3)).resize(size, Image.Resampling.BICUBIC)
    grain = Image.frombytes("L", size, rnd.randbytes(size[0] * size[1])).filter(ImageFilter.GaussianBlur(1))
    out = io.BytesIO()
    Image.blend(base, Image.merge("RGB", (grain, grain, grain)), 0.25).save(out, "JPEG", quality=88, **options)
    return out.getvalue()


def measure(job: tuple[str, str, int]) -> tuple[str, str, int, int]:
    kind, fill, first = job
    flagged = total = 0
    for seed in range(first, first + 15):
        good, other = photo(seed, KINDS[kind]), photo(seed + 5000, KINDS[kind])
        rnd = random.Random(seed)
        for _ in range(1 if fill == "undamaged" else 4):
            data = bytearray(good)
            if fill != "undamaged":
                start = rnd.randrange(len(good) // 4, len(good) * 3 // 4) // 4096 * 4096  # clusters are aligned
                n = min(rnd.choice((4096, 8192, 32768)), (len(good) - start) // 2)
                data[start : start + n] = {"zeros": bytes(n), "random": rnd.randbytes(n),
                                           "other photo": other[4096 : 4096 + n].ljust(n, b"\0")}[fill]
            result = check_jpeg(bytes(data))
            total += 1
            flagged += result is not None and not result.intact
    return kind, fill, flagged, total


def main() -> None:
    jobs = [(k, f, n) for k in KINDS for f in FILLS for n in (0, 100, 200, 300)]
    sums: dict[tuple[str, str], list[int]] = {}
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 2) // 2)) as pool:
        for kind, fill, flagged, total in pool.map(measure, jobs):
            s = sums.setdefault((kind, fill), [0, 0])
            s[0] += flagged
            s[1] += total
    print(f"{'JPEG kind':<18}{'overwritten with':<18}called damaged")
    for (kind, fill), (flagged, total) in sums.items():
        print(f"{kind:<18}{fill:<18}{flagged} of {total}")


if __name__ == "__main__":
    main()
