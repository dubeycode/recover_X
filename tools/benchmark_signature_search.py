"""Speed of the signature search: regular expressions (Python) against the C++ module, on the same data.

    python -m tools.benchmark_signature_search [--mib 256]

Data: zero-filled space, random bytes, and random bytes with many header-like patterns. Needs the native module
(``python -m tools.build_native``); without it only the Python figure is printed.
"""

from __future__ import annotations

import argparse
import random
import time

from recoverx import native
from recoverx.engines.carving.carver import CarveSettings, SignatureCarver

CHUNK = 8 << 20


def _data(kind: str, size: int) -> bytes:
    rng = random.Random(1)
    if kind == "zeros":
        return bytes(size)
    block = bytearray(rng.randbytes(1 << 20))
    if kind == "headers":
        for _ in range(4000):
            at = rng.randrange(0, len(block) - 16)
            block[at:at + 8] = rng.choice([b"\xff\xd8\xff\xe0", b"\x89PNG\r\n\x1a\n", b"%PDF-1.4", b"PK\x03\x04\x14\x00",
                                           b"ftypisom", b"RIFF\0\0\0\0WAVE"])
    return bytes(block) * (size >> 20)


def _speed(carver: SignatureCarver, chunks: list[bytes], use_native: bool) -> float:
    start = time.perf_counter()
    for data in chunks:
        carver.settings.native_search = use_native
        found = carver._native_found(data, len(data)) if use_native else None
        if found is None:
            for _ft, rx in carver._regexes:
                for _m in rx.finditer(data):
                    pass
    return sum(len(c) for c in chunks) / (time.perf_counter() - start) / (1 << 20)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mib", type=int, default=256)
    size = ap.parse_args().mib << 20
    carver = SignatureCarver(CarveSettings())
    print(f"native module: {native.media_status()}")
    print(f"{'data':<10}{'Python regex':>16}{'C++':>12}{'factor':>9}")
    for kind in ("zeros", "random", "headers"):
        data = _data(kind, size)
        chunks = [data[i:i + CHUNK] for i in range(0, len(data), CHUNK)]
        py = _speed(carver, chunks, False)
        cpp = _speed(carver, chunks, True) if native.media_status() == "active" else 0.0
        print(f"{kind:<10}{py:>11.0f} MiB/s{(f'{cpp:.0f} MiB/s' if cpp else '-'):>12}{(f'{cpp / py:.1f}x' if cpp else '-'):>9}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
