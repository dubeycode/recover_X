"""The C++ signature search must give exactly what the regular expressions give."""

from __future__ import annotations

import random

import pytest

from recoverx import native
from recoverx.engines.carving import carver as carver_module
from recoverx.engines.carving.carver import CarveSettings, CarveStats, SignatureCarver
from recoverx.engines.carving.types import FileType
from recoverx.sources.base import ByteSource

needs_native = pytest.mark.skipif(native.media_status() != "active", reason="native module not built")

_PIECES = [b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xd8\xff\xe1", b"\x89PNG\r\n\x1a\n", b"%PDF-1.7", b"PK\x03\x04\x14",
           b"\x00\x00\x00\x18ftypisom", b"ftypheic", b"RIFF\x24\x00\x00\x00WAVEfmt ", b"PK\x03\x04\x50", b"\xff\xd8\xff\xff",
           b"3gp5", b"ftypM4A ", b"ftyp3g2c", b"RIFF"]


def _random_block(rng: random.Random, size: int) -> bytes:
    out = bytearray(rng.randbytes(size) if rng.random() < 0.5 else bytes(size))
    for _ in range(rng.randrange(0, 60)):
        piece = rng.choice(_PIECES)
        at = rng.randrange(0, size)
        out[at:at + len(piece)] = piece
    return bytes(out[:size])


def _regex_hits(data: bytes, want: int, types: tuple[FileType, ...]) -> list[tuple[int, FileType]]:
    found = []
    for ft in types:
        for m in carver_module.re.compile(carver_module._SEARCH[ft], carver_module.re.DOTALL).finditer(data):
            if m.start() >= want:
                break
            found.append((m.start(), ft))
    return found


@needs_native
def test_native_search_equals_regular_expressions():
    rng = random.Random(2026)
    all_types = carver_module._ALL_TYPES
    for round_ in range(400):
        size = rng.randrange(1, 5000)
        data = _random_block(rng, size)
        want = rng.randrange(0, size + 1) if round_ % 3 else size
        types = tuple(rng.sample(all_types, rng.randrange(1, len(all_types) + 1))) if round_ % 2 else all_types
        sc = SignatureCarver(CarveSettings(file_types=types))
        native_found = sc._native_found(data, want)
        assert native_found is not None
        assert sorted(native_found, key=lambda h: (h[0], h[1].value)) == \
            sorted(_regex_hits(data, want, types), key=lambda h: (h[0], h[1].value)), round_
        # The same order as the regular expressions give them, because the carver sorts stably afterwards.
        assert native_found == _regex_hits(data, want, types), round_


class _Memory(ByteSource):
    def __init__(self, data: bytes) -> None:
        self._d = data

    @property
    def size(self) -> int:
        return len(self._d)

    def read_at(self, offset: int, length: int) -> bytes:
        return self._d[offset:offset + length]


@needs_native
def test_carver_result_is_the_same_with_and_without_native(tmp_path):
    rng = random.Random(5)
    image = b"".join(_random_block(rng, 20_000) for _ in range(40))

    def run(use_native: bool):
        cands = []
        stats = SignatureCarver(CarveSettings(chunk_size=8192, native_search=use_native)).carve(
            _Memory(image), lambda c: cands.append((c.file_type, c.offset, c.length, c.sha256)), stats=CarveStats())
        return cands, stats.signature_hits, stats.rejected_signatures

    assert run(True) == run(False)


def test_carver_works_when_the_native_module_cannot_answer(monkeypatch):
    monkeypatch.setattr(native, "find_signatures", lambda *a, **k: None)
    data = b"\x00" * 100 + b"%PDF-1.4\n" + b"\x00" * 100
    hits = []
    SignatureCarver(CarveSettings(chunk_size=4096)).carve(_Memory(data), lambda c: hits.append(c.offset))
    assert hits in ([], [100])  # found or rejected as too short, but no exception


def test_native_search_is_not_used_when_switched_off(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("native search must not be called")

    monkeypatch.setattr(native, "find_signatures", boom)
    SignatureCarver(CarveSettings(native_search=False)).carve(_Memory(b"%PDF-1.4" + bytes(50)), lambda c: None)
