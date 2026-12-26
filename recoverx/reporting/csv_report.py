"""CSV exports of findings, exports and the audit trail.

Cells that a spreadsheet would treat as a formula (starting with = + - @, tab
or CR) are prefixed with an apostrophe: customer references and file names are
untrusted text.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from recoverx.reporting.model import CaseReport
from recoverx.utils.paths import open_new_file

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value: object) -> object:
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def _write(directory: Path, name: str, header: list[str], rows: list[list[object]]) -> Path:
    path, fh = open_new_file(directory, name)
    with fh, open(fh.fileno(), "w", newline="", encoding="utf-8-sig", closefd=False) as text:
        w = csv.writer(text)
        w.writerow(header)
        for row in rows:
            w.writerow([safe_cell(v) for v in row])
    return path


def write_csv_files(r: CaseReport, directory: Path) -> list[Path]:
    case_no = r.case["case_number"]
    findings = _write(directory, "findings.csv", [
        "case_number", "finding_id", "scan_id", "candidate", "file_type", "source_offset", "size_bytes",
        "validation_status", "end_marker_found", "duplicate_of", "sha256", "validation_detail", "recovery_id",
        "original_name", "original_path", "recovery_status", "confidence", "completeness", "recovery_method",
        "allocation_status", "failure_reason", "storage_source"],
        [[case_no, f["id"], f["scan_id"], f["filename"], f["file_type"], f["source_offset"], f["file_size"],
          f["validation_status"], bool(f["end_marker_found"]), f["duplicate_of"] or "", f["content_hash"],
          f["validation_detail"], *(f[k] or "" for k in (
              "recovery_id", "original_name", "original_path", "recovery_status", "confidence", "completeness",
              "recovery_method", "allocation_status", "failure_reason", "storage_source"))] for f in r.findings])
    exports = _write(directory, "exports.csv", [
        "case_number", "export_id", "kind", "finding_id", "source_reference", "destination_path", "size_bytes",
        "sha256", "exported_at"],
        [[case_no, e["id"], e["export_kind"], e["finding_id"] or "", e["source_reference"], e["destination_path"],
          e["file_size"], e["exported_hash"], e["exported_at"]] for e in r.exports])
    audit = _write(directory, "audit_trail.csv", ["case_number", "timestamp", "action", "operator", "details"],
                   [[case_no, a["timestamp"], a["action"], a["actor"], json.dumps(a["details"], ensure_ascii=False)]
                    for a in r.audit])
    return [findings, exports, audit]
