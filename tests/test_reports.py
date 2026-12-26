"""Case reports: content, escaping, CSV safety, PDF output, DB records and audit."""

from __future__ import annotations

import csv
import hashlib
import os
from pathlib import Path

import pytest

from recoverx.core.config import AppConfig
from recoverx.core.errors import AuthorizationError
from recoverx.database.repository import Repository
from recoverx.engines.carving.types import FileType
from recoverx.reporting.csv_report import safe_cell, write_csv_files
from recoverx.reporting.html_report import render_html
from recoverx.reporting.model import build_case_report
from recoverx.services.case_service import CaseService
from recoverx.services.export_service import ExportService
from recoverx.services.recovery_service import RecoveryService
from recoverx.services.report_service import ReportService
from recoverx.services.scan_service import ScanService
from tools.rx_images import FatImage

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def qapp():
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def worked_case(data_dir, tmp_path, make):
    cfg = AppConfig.load()
    cfg.operator_name = "tech1"
    cfg.allow_same_volume_export = True
    repo = Repository(cfg.db_path)
    cases = CaseService(repo, "tech1")
    case = cases.create_case(customer_reference="=HYPERLINK(\"x\")<script>alert(1)</script>",
                             device_reference="SanDisk 16GB", authorized_by="Owner A",
                             authorization_scope="Photos on SD card", owner_authorization_confirmed=True)
    img = tmp_path / "src" / "card.img"
    img.parent.mkdir()
    png = bytearray(make["png"]())
    png[png.find(b"IDAT") + 6] ^= 0xFF  # one corrupted candidate
    img.write_bytes(make["jpeg"]() + b"\x00" * 3000 + bytes(png) + b"\x00" * 3000 + make["pdf"]() + b"\x00" * 100)
    scans = ScanService(repo, cfg)
    src = scans.register_image_source(case.id, img)
    scan = scans.run_carve_scan(case.id, src.id, tuple(FileType))
    out = tmp_path / "out"
    out.mkdir()
    ids = [f["id"] for f in scans.findings(scan.scan_id) if f["validation_status"] == "validated"]
    ExportService(repo, cfg).export_findings(case.id, ids, out)
    return cfg, repo, case, src


def test_report_model_facts(worked_case):
    cfg, repo, case, src = worked_case
    r = build_case_report(repo, case.id, "tech1")
    assert r.totals["candidates"] == 3 and r.totals["validated"] == 2 and r.totals["corrupted"] == 1
    assert r.totals["exported_files"] == 2
    assert any(src.source_hash in f for f in r.facts)
    assert any("2 recovered file(s) exported" in f for f in r.facts)
    assert any("not a measured recovery rate" in a for a in r.assumptions)
    assert r.limitations and not any("%" in x for x in r.facts if "probab" in x)


def test_html_escapes_untrusted_text(worked_case):
    _, repo, case, src = worked_case
    html = render_html(build_case_report(repo, case.id, "tech1"))
    assert "<script>" not in html and "&lt;script&gt;" in html
    for needle in (case.case_number, src.source_hash, "Observed facts", "Interpretation", "Technical limitations",
                   "Audit trail", "Corrupted"):
        assert needle in html


def test_report_shows_recovery_status_and_original_names(data_dir, tmp_path, make):
    cfg = AppConfig.load()
    repo = Repository(cfg.db_path)
    case = CaseService(repo, "t").create_case(customer_reference="c", device_reference="", authorized_by="O",
                                              authorization_scope="s", owner_authorization_confirmed=True)
    img = FatImage()
    img.add_file("/=EVIL.JPG", make["jpeg"](), start=200)
    img.add_file("/EMPTY.JPG", b"", start=0)
    img.delete("/=EVIL.JPG")
    img.delete("/EMPTY.JPG")
    scans = ScanService(repo, cfg)
    src = scans.register_image_source(case.id, img.save(tmp_path / "card.img"))
    scan = RecoveryService(repo, cfg, scans).quick_scan(case.id, src.id)
    with repo.transaction() as conn:  # a result without a position, as ext4 metadata-only records have
        assert conn.execute("UPDATE findings SET source_offset=-1 WHERE scan_id=? AND file_size=0",
                            (scan.scan_id,)).rowcount == 1
    report = build_case_report(repo, case.id, "t")
    html = render_html(report)
    assert "EVIL.JPG" in html and "Recoverable" in html and "0x-1" not in html
    assert any(f.startswith("Recovery status of the candidates: 1 recoverable") for f in report.facts)
    out = tmp_path / "csv"
    out.mkdir()
    with open(write_csv_files(report, out)[0], newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    found = next(r for r in rows if "EVIL" in r["original_name"])
    assert found["recovery_status"] == "recoverable" and found["recovery_method"] == "fat_deleted_entry"
    assert not any(v.startswith("=") for r in rows for v in r.values())


def test_csv_formula_injection_neutralised():
    assert safe_cell("=1+1") == "'=1+1"
    assert safe_cell("@SUM(A1)") == "'@SUM(A1)"
    assert safe_cell("photo.jpg") == "photo.jpg"
    assert safe_cell(5) == 5


def test_generate_all_formats(worked_case, qapp):
    cfg, repo, case, _ = worked_case
    svc = ReportService(repo, cfg)
    dest = svc.default_destination()
    r1 = svc.generate(case.id, dest)
    r2 = svc.generate(case.id, dest)
    assert r1.folder != r2.folder and not r1.errors
    fmts = sorted(f for f, _, _ in r1.files)
    assert fmts == ["csv", "csv", "csv", "html", "pdf"]
    for _, path, digest in r1.files:
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    pdf = next(p for f, p, _ in r1.files if f == "pdf")
    assert pdf.read_bytes()[:5] == b"%PDF-"
    from PySide6.QtPdf import QPdfDocument
    doc = QPdfDocument()
    doc.load(str(pdf))
    text = " ".join(doc.getAllText(i).text() for i in range(doc.pageCount()))
    for needle in ("RecoverX Recovery Report", case.case_number, "Observed facts", "Technical limitations"):
        assert needle in text, needle  # real glyphs, not missing-font boxes
    findings_csv = next(p for f, p, _ in r1.files if p.name == "findings.csv")
    with open(findings_csv, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 3 and {r["validation_status"] for r in rows} == {"validated", "corrupted"}
    assert len(svc.list_reports(case.id)) == 10
    actions = [a["action"] for a in CaseService(repo, "x").audit_trail(case.id)]
    assert actions.count("report_generated") == 2


def test_report_without_gui_app_still_writes_html_and_csv(worked_case, monkeypatch):
    cfg, repo, case, _ = worked_case
    from PySide6.QtGui import QGuiApplication
    monkeypatch.setattr(QGuiApplication, "instance", staticmethod(lambda: None))
    r = ReportService(repo, cfg).generate(case.id, Path(cfg.data_dir), ("html", "pdf", "csv"))
    assert [f for f, _, _ in r.files].count("pdf") == 0
    assert r.errors and r.errors[0].startswith("PDF:")


def test_closed_case_can_be_reported_unauthorized_cannot(worked_case, qapp):
    cfg, repo, case, _ = worked_case
    CaseService(repo, "t").close_case(case.id)
    assert ReportService(repo, cfg).generate(case.id, Path(cfg.data_dir), ("html",)).files
    with repo.transaction() as conn:
        conn.execute("UPDATE cases SET authorization_status='revoked' WHERE id=?", (case.id,))
    with pytest.raises(AuthorizationError):
        ReportService(repo, cfg).generate(case.id, Path(cfg.data_dir), ("html",))


def test_empty_case_report(data_dir):
    cfg = AppConfig.load()
    repo = Repository(cfg.db_path)
    case = CaseService(repo, "t").create_case(customer_reference="E", device_reference="", authorized_by="O",
                                               authorization_scope="s", owner_authorization_confirmed=True)
    html = render_html(build_case_report(repo, case.id, "t"))
    assert "No sources were registered" in html and "No scans were run" in html
