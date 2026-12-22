"""Signature carving on synthetic images with known ground truth."""

from __future__ import annotations

import pytest

from recoverx.core.errors import OperationCancelled
from recoverx.engines.carving.carver import CarveSettings, SignatureCarver
from recoverx.engines.carving.types import FileType
from recoverx.sources.base import BytesSource
from recoverx.utils.cancel import CancelToken
from recoverx.validation.status import ValidationStatus as VS


def carve(data: bytes, **kw):
    found = []
    stats = SignatureCarver(CarveSettings(**kw)).carve(BytesSource(data), found.append)
    return found, stats


def test_carves_each_supported_type_exactly(make):
    jpg, png, pdf = make["jpeg"](), make["png"](), make["pdf"]()
    parts = [b"\x00" * 1000, jpg, b"\x00" * 3000, png, make["noise"](5000), pdf, b"\x00" * 777]
    image = b"".join(parts)
    found, stats = carve(image)
    assert [(c.file_type, c.offset, c.length) for c in found] == [
        (FileType.JPEG, 1000, len(jpg)),
        (FileType.PNG, 1000 + len(jpg) + 3000, len(png)),
        (FileType.PDF, 1000 + len(jpg) + 3000 + len(png) + 5000, len(pdf)),
    ]
    assert all(c.validation.status is VS.VALIDATED for c in found), [c.validation for c in found]
    for c, original in zip(found, (jpg, png, pdf)):
        assert image[c.offset : c.offset + c.length] == original
    assert stats.candidates == 3


def test_signature_spanning_chunk_boundary_is_found(make):
    png = make["png"]()
    for start in (4090, 4093, 4095, 4096):
        image = b"\x00" * start + png + b"\x00" * 100
        found, _ = carve(image, chunk_size=4096)
        assert [(c.offset, c.length) for c in found] == [(start, len(png))], start


def test_embedded_thumbnail_is_not_split(make):
    jpg = make["jpeg_thumb"]()
    found, stats = carve(b"\x00" * 512 + jpg)
    assert len(found) == 1
    assert found[0].length == len(jpg)  # did not stop at the thumbnail's EOI
    assert found[0].validation.status is VS.VALIDATED
    assert stats.embedded_skipped == 1


def test_truncated_jpeg_is_incomplete(make):
    jpg = make["jpeg"](200, 150)
    found, _ = carve(b"\x00" * 100 + jpg[: len(jpg) // 2])
    assert len(found) == 1 and found[0].validation.status is VS.INCOMPLETE
    assert not found[0].boundary.end_found


def test_fragmented_jpeg_tail_missing_is_not_validated(make):
    jpg = make["jpeg"](200, 150)
    found, _ = carve(jpg[: len(jpg) // 2] + b"\x00" * 50_000)
    assert found[0].validation.status is VS.INCOMPLETE


def test_png_critical_crc_error_is_corrupted(make):
    png = bytearray(make["png"]())
    idat = png.find(b"IDAT")
    png[idat + 6] ^= 0xFF  # damage compressed data, CRC no longer matches
    found, _ = carve(bytes(png))
    assert found[0].validation.status is VS.CORRUPTED
    assert "IDAT" in found[0].validation.detail


def test_png_ancillary_crc_error_is_partially_valid(make):
    png = make["png"]()
    iend = png.rfind(b"IEND") - 4
    bad_text = make["chunk"](b"tEXt", b"Comment\x00hello", good_crc=False)
    found, _ = carve(png[:iend] + bad_text + png[iend:])
    assert found[0].validation.status is VS.PARTIALLY_VALID


def test_exact_duplicates_are_linked(make):
    jpg = make["jpeg"]()
    found, _ = carve(jpg + b"\x00" * 100 + jpg + b"\x00" * 100 + make["jpeg"](seed=5))
    assert [c.duplicate_of_index for c in found] == [None, 0, None]


def test_false_positive_headers_are_rejected(make):
    junk = b"\xff\xd8\xff\xe0" + make["noise"](2000, seed=3) + b"%PDF-xx" + b"\x89PNG\r\n\x1a\n" + b"\x00" * 50
    found, stats = carve(junk)
    assert found == []
    assert stats.rejected_signatures == 3


def test_empty_and_tiny_sources():
    assert carve(b"")[0] == []
    assert carve(b"\xff\xd8")[0] == []


def test_pdf_incremental_update_included(make):
    pdf = make["pdf_update"](make["pdf"]())
    found, _ = carve(b"\x00" * 64 + pdf + b"\x00" * 64)
    assert found[0].length == len(pdf)
    assert found[0].validation.status is VS.VALIDATED
    assert found[0].boundary.extra["incremental_updates"] == 1


def test_pdf_stops_at_next_pdf_and_without_eof_is_incomplete(make):
    pdf = make["pdf"]()
    truncated = pdf[: pdf.find(b"startxref")]
    found, _ = carve(truncated + pdf)
    assert [c.validation.status for c in found] == [VS.INCOMPLETE, VS.VALIDATED]
    assert found[0].length == len(truncated)


def test_pdf_bad_startxref_is_partially_valid(make):
    pdf = make["pdf"]()
    i = pdf.rfind(b"startxref\n") + len(b"startxref\n")
    j = pdf.find(b"\n", i)
    broken = pdf[:i] + b"12" + pdf[j:]
    found, _ = carve(broken)
    assert found[0].validation.status is VS.PARTIALLY_VALID


def test_max_size_limit_marks_large_file_incomplete(make):
    jpg = make["jpeg"](400, 300)
    found, _ = carve(jpg, max_bytes={FileType.JPEG: len(jpg) // 2, FileType.PNG: 1 << 20, FileType.PDF: 1 << 20})
    assert found[0].validation.status is VS.INCOMPLETE
    assert found[0].length <= len(jpg) // 2


def test_type_filter(make):
    image = make["jpeg"]() + make["png"]() + make["pdf"]()
    found, _ = carve(image, file_types=(FileType.PNG,))
    assert [c.file_type for c in found] == [FileType.PNG]


def test_cancellation_keeps_partial_results(make):
    image = b"".join(make["jpeg"](seed=i) + b"\x00" * 9000 for i in range(5))
    token = CancelToken()
    got = []

    def on(c):
        got.append(c)
        token.cancel()

    with pytest.raises(OperationCancelled):
        SignatureCarver(CarveSettings(chunk_size=8192)).carve(BytesSource(image), on, cancel=token)
    assert len(got) == 1 and got[0].validation.status is VS.VALIDATED
