"""Generate case reports into a new folder, hash every file and record it."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from recoverx.core.config import AppConfig
from recoverx.core.errors import AuthorizationError, RecoverXError
from recoverx.database.repository import Repository, utc_now
from recoverx.reporting.csv_report import write_csv_files
from recoverx.reporting.html_report import render_html
from recoverx.reporting.model import build_case_report
from recoverx.reporting.pdf_report import render_pdf
from recoverx.utils.hashing import sha256_file
from recoverx.utils.paths import create_unique_dir, open_new_file

log = logging.getLogger(__name__)

FORMATS = ("html", "pdf", "csv")


@dataclass
class ReportResult:
    folder: Path
    files: list[tuple[str, Path, str]] = field(default_factory=list)  # (format, path, sha256)
    errors: list[str] = field(default_factory=list)


class ReportService:
    def __init__(self, repo: Repository, config: AppConfig) -> None:
        self.repo = repo
        self.config = config

    def default_destination(self) -> Path:
        d = self.config.data_dir / "reports"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def generate(self, case_id: int, dest_parent: Path, formats: tuple[str, ...] = FORMATS) -> ReportResult:
        unknown = set(formats) - set(FORMATS)
        if unknown or not formats:
            raise RecoverXError(f"Choose report formats from {', '.join(FORMATS)}.")
        row = self.repo.one("SELECT authorization_status FROM cases WHERE id=?", (case_id,))
        if row is None:
            raise RecoverXError(f"Case {case_id} not found.")
        if row["authorization_status"] != "authorized":
            # Closed cases may be reported; cases without authorization may not.
            raise AuthorizationError("Reports can only be generated for cases with recorded authorization.")
        if not dest_parent.is_dir():
            raise RecoverXError(f"Destination folder does not exist: {dest_parent}")

        report = build_case_report(self.repo, case_id, self.config.operator_name)
        number = report.case["case_number"]
        folder = create_unique_dir(dest_parent, f"RecoverX_Report_{number}_{datetime.now():%Y%m%d_%H%M%S}")
        result = ReportResult(folder)
        html = render_html(report)

        if "html" in formats:
            path, fh = open_new_file(folder, f"{number}_report.html")
            with fh:
                fh.write(html.encode("utf-8"))
            result.files.append(("html", path, sha256_file(path)))
        if "pdf" in formats:
            path = folder / f"{number}_report.pdf"
            try:
                render_pdf(html, path, f"RecoverX report {number}")
                result.files.append(("pdf", path, sha256_file(path)))
            except (RecoverXError, OSError) as exc:
                result.errors.append(f"PDF: {exc}")
        if "csv" in formats:
            for path in write_csv_files(report, folder):
                result.files.append(("csv", path, sha256_file(path)))

        with self.repo.transaction() as conn:
            for fmt, path, digest in result.files:
                conn.execute(
                    "INSERT INTO reports(case_id, report_format, file_path, sha256, generated_at, generated_by) "
                    "VALUES (?,?,?,?,?,?)", (case_id, fmt, str(path), digest, utc_now(), self.config.operator_name))
            self.repo.add_audit(conn, case_id, "report_generated", self.config.operator_name,
                                {"folder": str(folder), "files": [(f, p.name, h) for f, p, h in result.files],
                                 "errors": result.errors})
        log.info("report generated", extra={"fields": {"case": number, "files": len(result.files)}})
        return result

    def list_reports(self, case_id: int) -> list[dict]:
        return [dict(r) for r in self.repo.query(
            "SELECT * FROM reports WHERE case_id=? ORDER BY id DESC", (case_id,))]
