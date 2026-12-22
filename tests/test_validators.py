"""Validator edge cases on hostile or unusual input."""

from __future__ import annotations

import io

from PIL import Image

from recoverx.engines.carving.carver import CarveSettings, SignatureCarver
from recoverx.sources.base import BytesSource
from recoverx.validation.duplicate_detector import DuplicateDetector
from recoverx.validation.status import ValidationStatus as VS


def _carve(data: bytes, **kw):
    out = []
    SignatureCarver(CarveSettings(**kw)).carve(BytesSource(data), out.append)
    return out


def test_png_pixel_bomb_is_not_decoded():
    img = Image.new("1", (9000, 9000))  # 81 Mpx > 64 Mpx safety limit, tiny on disk
    buf = io.BytesIO()
    img.save(buf, "PNG")
    found = _carve(buf.getvalue())
    assert found[0].validation.status is VS.NOT_VALIDATED
    assert "safety limit" in found[0].validation.detail


def test_decode_size_limit_reports_not_validated(make):
    jpg = make["jpeg"](300, 200)
    assert _carve(jpg)[0].validation.status is VS.VALIDATED
    limited = _carve(jpg, max_decode_bytes=len(jpg) - 1)[0].validation
    assert limited.status is VS.NOT_VALIDATED
    assert "decode safety limit" in limited.detail


def test_jpeg_with_valid_structure_but_bad_data_is_corrupted(make):
    jpg = bytearray(make["jpeg"](120, 90))
    dht = jpg.find(b"\xff\xc4")
    # wreck the Huffman table definition: structure still walks, decoding must fail
    for i in range(dht + 5, dht + 21):
        jpg[i] = 0xFE
    found = _carve(bytes(jpg))
    assert found and found[0].validation.status is VS.CORRUPTED


def test_validated_status_explains_checks(make):
    found = _carve(make["png"]())
    assert "chunk CRC-32" in found[0].validation.summary()
    assert "full decode" in found[0].validation.summary()


def test_duplicate_detector():
    d: DuplicateDetector[int] = DuplicateDetector()
    assert d.check("a", 1) is None
    assert d.check("b", 2) is None
    assert d.check("a", 3) == 1


def test_every_status_has_label_and_explanation():
    for s in VS:
        assert s.label and s.explanation
