"""Regression tests for findings in docs/REVIEW_carving_export.md."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager

import pytest

from recoverx.core.config import AppConfig
from recoverx.database.repository import Repository
from recoverx.engines.carving.carver import CarveSettings, SignatureCarver
from recoverx.engines.carving.jpeg import scan_jpeg
from recoverx.engines.carving.reader import BoundedReader
from recoverx.engines.carving.types import LIMIT_NOTE, FileType
from recoverx.services.case_service import CaseService
from recoverx.services.export_service import ExportService
from recoverx.services.scan_service import ScanService
from recoverx.sources.base import BytesSource
from recoverx.validation.status import ValidationStatus as VS

MiB = 1024 * 1024


def carve(data: bytes, **kw):
    out = []
    SignatureCarver(CarveSettings(**kw)).carve(BytesSource(data), out.append)
    return out


# ---- review #1: linearized PDFs ------------------------------------------------
def test_large_linearized_pdf_is_carved_whole(make):
    pdf = make["pdf_linearized"](5 * MiB)
    assert len(pdf) > 5 * MiB
    found = carve(b"\x00" * 512 + pdf + b"\x00" * 512)
    assert len(found) == 1
    c = found[0]
    assert (c.offset, c.length) == (512, len(pdf))
    assert c.validation.status is VS.VALIDATED
    assert c.boundary.extra["linearized"] == 1


def test_linearized_length_not_confirmed_falls_back(make):
    pdf = make["pdf_linearized"](10_000, declared_length=5000)  # /L points into page data, no %%EOF there
    c = carve(pdf)[0]
    assert any("not confirmed" in n for n in c.boundary.notes)
    assert c.boundary.extra["linearized"] == 0


def test_linearized_beyond_source_end_is_incomplete(make):
    pdf = make["pdf_linearized"](50_000)
    c = carve(pdf[: len(pdf) // 2])[0]
    assert c.validation.status is VS.INCOMPLETE
    assert c.boundary.extra["length_is_limit"] == 1


# ---- review #4: length capped at the limit is labelled ----------------------------
def test_length_at_limit_is_flagged(make):
    jpg = make["jpeg"](400, 300)
    c = carve(jpg, max_bytes={FileType.JPEG: len(jpg) // 2, FileType.PNG: MiB, FileType.PDF: MiB})[0]
    assert c.boundary.extra.get("length_is_limit") == 1
    assert LIMIT_NOTE in c.validation.detail
    png = make["png"]()
    c = carve(png[:-20])[0]
    assert c.validation.status is VS.INCOMPLETE and c.boundary.extra.get("length_is_limit") == 1


def test_complete_files_are_not_flagged(make):
    for c in carve(make["jpeg"]() + make["png"]() + make["pdf"]()):
        assert "length_is_limit" not in c.boundary.extra


# ---- review #5 / #7 ----------------------------------------------------------------
def test_png_ihdr_must_be_13_bytes(make):
    bad = b"\x89PNG\r\n\x1a\n" + make["chunk"](b"IHDR", b"\x00" * 12) + make["chunk"](b"IEND", b"")
    found, = [SignatureCarver().carve(BytesSource(bad), lambda c: None)]
    assert found.rejected_signatures == 1 and found.candidates == 0


def test_jpeg_fill_bytes_before_marker(make):
    jpg = make["jpeg"]()
    padded = jpg[:-2] + b"\xff\xff\xff" + jpg[-2:]  # legal fill bytes before EOI
    b = scan_jpeg(BoundedReader(BytesSource(padded), 0, len(padded)))
    assert b.end_found and b.length == len(padded)


# ---- review #2 / #3: export service --------------------------------------------------
@pytest.fixture
def env(data_dir, tmp_path, make):
    cfg = AppConfig.load()
    cfg.allow_same_volume_export = True
    repo = Repository(cfg.db_path)
    cases = CaseService(repo, "t")
    case = cases.create_case(customer_reference="C", device_reference="", authorized_by="O", authorization_scope="s",
                             owner_authorization_confirmed=True)
    img = tmp_path / "src" / "card.img"
    img.parent.mkdir()
    img.write_bytes(make["png"]() + b"\x00" * 1000 + make["jpeg"]() + b"\x00" * 1000)
    scans = ScanService(repo, cfg)
    src = scans.register_image_source(case.id, img)
    scan = scans.run_carve_scan(case.id, src.id, (FileType.JPEG, FileType.PNG))
    ids = [f["id"] for f in scans.findings(scan.scan_id)]
    out = tmp_path / "out"
    out.mkdir()
    return repo, cases, case, ExportService(repo, cfg), ids, img, out


def test_resized_source_fails_every_finding_with_same_reason(env):
    repo, cases, case, exports, ids, img, out = env
    with open(img, "ab") as fh:
        fh.write(b"\x00")
    s = exports.export_findings(case.id, ids, out)
    assert s.exported == 0 and len(s.failed) == 2
    assert all("size changed" in f for f in s.failed)


def test_db_error_on_one_file_is_isolated_and_cleaned_up(env, monkeypatch):
    repo, cases, case, exports, ids, img, out = env
    real = repo.transaction
    calls = {"n": 0}

    @contextmanager
    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise sqlite3.OperationalError("disk I/O error")
        with real() as conn:
            yield conn

    monkeypatch.setattr(repo, "transaction", flaky)
    s = exports.export_findings(case.id, ids, out)
    assert s.exported == 1 and len(s.failed) == 1 and "disk I/O" in s.failed[0]
    files = [p for p in s.destination.rglob("*") if p.is_file() and p.name != "manifest.csv"]
    assert len(files) == 1  # the file without an export record was removed
    assert cases.audit_trail(case.id)[-1]["action"] == "export_completed"


def test_unexpected_error_is_audited_as_failed(env, monkeypatch):
    repo, cases, case, exports, ids, img, out = env

    def boom(*a, **k):
        raise RuntimeError("bug")

    monkeypatch.setattr(ExportService, "_open_checked", staticmethod(boom))
    with pytest.raises(RuntimeError):
        exports.export_findings(case.id, ids, out)
    last = cases.audit_trail(case.id)[-1]
    assert last["action"] == "export_failed" and "bug" in last["details_json"]


def test_manifest_failure_is_reported_and_audited(env, monkeypatch):
    repo, cases, case, exports, ids, img, out = env

    def fail(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(ExportService, "_manifest", staticmethod(fail))
    s = exports.export_findings(case.id, ids, out)
    assert s.manifest is None and any("manifest" in f for f in s.failed)
    assert "manifest not written" in cases.audit_trail(case.id)[-1]["details_json"]
