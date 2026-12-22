"""End-to-end service workflow on a synthetic SD-card image."""

from __future__ import annotations

import csv
import hashlib
import os
import sqlite3
from pathlib import Path

import pytest

from recoverx.core.config import AppConfig
from recoverx.core.errors import AuthorizationError, ExportError, SourceError
from recoverx.database.repository import Repository
from recoverx.database.schema import SCHEMA_VERSION
from recoverx.engines.carving.types import FileType
from recoverx.services.case_service import CaseService
from recoverx.services.export_service import ExportService
from recoverx.services.scan_service import ScanService
from recoverx.utils.cancel import CancelToken
from recoverx.utils.paths import open_new_file, safe_component


@pytest.fixture
def env(data_dir: Path):
    cfg = AppConfig.load()
    cfg.operator_name = "tester"
    cfg.allow_same_volume_export = True  # tmp dirs share a drive in CI
    cfg.chunk_size = 64 * 1024
    repo = Repository(cfg.db_path)
    return cfg, repo, CaseService(repo, "tester"), ScanService(repo, cfg), ExportService(repo, cfg)


def new_case(cases: CaseService):
    return cases.create_case(customer_reference="Cust-42", device_reference="SanDisk 32GB",
                             authorized_by="A. Owner", authorization_scope="SD card photos",
                             owner_authorization_confirmed=True)


def sd_image(tmp_path: Path, make) -> tuple[Path, list[bytes]]:
    files = [make["jpeg"](seed=1), make["png"](), make["pdf"](), make["jpeg"](seed=1)]
    body = b"".join(f + b"\x00" * 70_000 for f in files)
    p = tmp_path / "images" / "card.img"
    p.parent.mkdir()
    p.write_bytes(b"\x00" * 4096 + body)
    return p, files


def test_case_requires_authorization(env):
    _, _, cases, _, _ = env
    with pytest.raises(AuthorizationError):
        cases.create_case(customer_reference="X", device_reference="", authorized_by="A", authorization_scope="s",
                          owner_authorization_confirmed=False)
    with pytest.raises(AuthorizationError):
        cases.create_case(customer_reference="X", device_reference="", authorized_by="", authorization_scope="",
                          owner_authorization_confirmed=True)
    c = new_case(cases)
    assert c.case_number.startswith("RX-") and c.is_authorized
    assert new_case(cases).case_number != c.case_number
    actions = [a["action"] for a in cases.audit_trail(c.id)]
    assert actions == ["case_created", "authorization_recorded"]


def test_full_workflow(env, tmp_path, make):
    cfg, repo, cases, scans, exports = env
    case = new_case(cases)
    img, files = sd_image(tmp_path, make)
    before = (hashlib.sha256(img.read_bytes()).hexdigest(), os.stat(img).st_mtime_ns)

    stages = []
    src = scans.register_image_source(case.id, img, progress=lambda p: stages.append(p.stage))
    assert src.source_hash == before[0]
    assert "Hashing source (SHA-256)" in stages

    seen = []
    summary = scans.run_carve_scan(case.id, src.id, (FileType.JPEG, FileType.PNG, FileType.PDF), on_finding=seen.append)
    assert summary.status == "completed"
    assert summary.findings == 4 == len(seen)
    rows = scans.findings(summary.scan_id)
    assert [r["file_type"] for r in rows] == ["jpeg", "png", "pdf", "jpeg"]
    assert all(r["validation_status"] == "validated" for r in rows)
    assert rows[3]["duplicate_of"] == rows[0]["id"] and rows[0]["duplicate_of"] is None

    # Source image untouched by registration + scan.
    assert (hashlib.sha256(img.read_bytes()).hexdigest(), os.stat(img).st_mtime_ns) == before

    out = tmp_path / "output"
    out.mkdir()
    s1 = exports.export_findings(case.id, [r["id"] for r in rows], out)
    s2 = exports.export_findings(case.id, [rows[0]["id"]], out)
    assert s1.exported == 4 and not s1.failed and s1.destination != s2.destination
    exported = sorted(p for p in s1.destination.rglob("*") if p.is_file() and p.name != "manifest.csv")
    assert sorted(p.read_bytes() for p in exported) == sorted(files)
    with open(s1.manifest, newline="", encoding="utf-8") as fh:
        manifest = list(csv.DictReader(fh))
    assert {m["sha256"] for m in manifest} == {hashlib.sha256(f).hexdigest() for f in files}
    assert repo.one("SELECT COUNT(*) n FROM exports")["n"] == 5

    scan = scans.list_scans(case.id)[0]
    assert scan["engine_version"] and scan["status"] == "completed"
    actions = [a["action"] for a in cases.audit_trail(case.id)]
    assert {"source_registered", "scan_started", "scan_completed", "export_completed"} <= set(actions)


def test_export_refuses_same_volume_and_source_folder(env, tmp_path, make):
    cfg, repo, cases, scans, exports = env
    case = new_case(cases)
    img, _ = sd_image(tmp_path, make)
    src = scans.register_image_source(case.id, img)
    s = scans.run_carve_scan(case.id, src.id, (FileType.PNG,))
    fid = scans.findings(s.scan_id)[0]["id"]
    with pytest.raises(ExportError, match="inside the source image's folder"):
        exports.export_findings(case.id, [fid], img.parent)
    cfg.allow_same_volume_export = False
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(ExportError, match="same drive"):
        exports.export_findings(case.id, [fid], out)


def test_export_detects_changed_source(env, tmp_path, make):
    _, _, cases, scans, exports = env
    case = new_case(cases)
    img, _ = sd_image(tmp_path, make)
    src = scans.register_image_source(case.id, img)
    s = scans.run_carve_scan(case.id, src.id, (FileType.PNG,))
    row = scans.findings(s.scan_id)[0]
    data = bytearray(img.read_bytes())
    data[row["source_offset"] + 40] ^= 0xFF
    img.write_bytes(bytes(data))
    out = tmp_path / "out"
    out.mkdir()
    summary = exports.export_findings(case.id, [row["id"]], out)
    assert summary.exported == 0 and "differ" in summary.failed[0]
    assert [p.name for p in summary.destination.rglob("*") if p.is_file()] == ["manifest.csv"]


def test_scan_rejects_resized_source_and_unauthorized_case(env, tmp_path, make):
    _, repo, cases, scans, _ = env
    case = new_case(cases)
    img, _ = sd_image(tmp_path, make)
    src = scans.register_image_source(case.id, img)
    with open(img, "ab") as fh:
        fh.write(b"\x00" * 10)
    s = scans.run_carve_scan(case.id, src.id, (FileType.PNG,))
    assert s.status == "failed" and "differs" in (s.error or "")

    with repo.transaction() as conn:
        conn.execute("UPDATE cases SET authorization_status='revoked' WHERE id=?", (case.id,))
    with pytest.raises(AuthorizationError):
        scans.run_carve_scan(case.id, src.id, (FileType.PNG,))
    with pytest.raises(AuthorizationError):
        scans.register_image_source(case.id, img)


def test_cancelled_scan_records_partial_results(env, tmp_path, make):
    _, _, cases, scans, _ = env
    case = new_case(cases)
    img, _ = sd_image(tmp_path, make)
    src = scans.register_image_source(case.id, img)
    token = CancelToken()
    s = scans.run_carve_scan(case.id, src.id, (FileType.JPEG, FileType.PNG, FileType.PDF),
                             on_finding=lambda f: token.cancel(), cancel=token)
    assert s.status == "cancelled" and s.findings == 1
    assert len(scans.findings(s.scan_id)) == 1


def test_raw_device_paths_refused(env):
    _, _, cases, scans, _ = env
    case = new_case(cases)
    with pytest.raises(SourceError, match="Direct device access"):
        scans.register_image_source(case.id, r"\\.\PhysicalDrive1")


def test_audit_log_is_append_only(env):
    _, repo, cases, _, _ = env
    new_case(cases)
    with pytest.raises(sqlite3.IntegrityError), repo.connect() as conn:
        conn.execute("UPDATE audit_logs SET action='x'")
    with pytest.raises(sqlite3.IntegrityError), repo.connect() as conn:
        conn.execute("DELETE FROM audit_logs")


def test_schema_version_and_reopen(env):
    cfg, repo, *_ = env
    Repository(cfg.db_path)  # re-opening runs no migrations twice
    assert repo.one("PRAGMA user_version")[0] == SCHEMA_VERSION


def test_config_ignores_bad_values(data_dir):
    cfg = AppConfig.load()
    cfg.ensure_dirs()
    cfg.config_path.write_text('{"chunk_size": 1, "jpeg_max_bytes": "x", "allow_same_volume_export": true, "evil": 1}')
    loaded = AppConfig.load()
    assert loaded.chunk_size == AppConfig().chunk_size and loaded.allow_same_volume_export is True


@pytest.mark.parametrize("raw,expected", [
    ("a/b\\c:d", "a_b_c_d"), ("CON", "_CON"), ("nul.txt", "_nul.txt"), ("..", "unnamed"), ("  x. ", "x"),
])
def test_safe_component(raw, expected):
    assert safe_component(raw) == expected


def test_open_new_file_never_overwrites(tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"original")
    p, fh = open_new_file(tmp_path, "a.jpg")
    fh.close()
    assert p.name == "a_1.jpg" and (tmp_path / "a.jpg").read_bytes() == b"original"
