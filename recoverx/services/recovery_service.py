"""Quick Scan, Deep Scan and Device Analysis on registered disk-image sources.

The UI (and any script) uses this service; it checks authorization, opens the
image read-only, runs the engine, stores every candidate with all result
fields, records scan statistics and writes the audit trail.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

from recoverx import ENGINE_VERSION
from recoverx.core.config import AppConfig
from recoverx.core.errors import OperationCancelled, RecoverXError, SourceError
from recoverx.database.repository import Repository, utc_now
from recoverx.engines.carving.carver import CarveProgress
from recoverx.engines.carving.types import FileType
from recoverx.engines.filesystem.volumes import open_layout
from recoverx.engines.recovery.analysis import AnalysisReport, analyze_image
from recoverx.engines.recovery.deep_engine import DeepScanEngine
from recoverx.engines.recovery.metadata_engine import MetadataRecoveryEngine
from recoverx.engines.recovery.model import RecoveryCandidate
from recoverx.security.authorization import require_authorized_case
from recoverx.services.scan_service import ScanService
from recoverx.sources.disk_image import DiskImageSource
from recoverx.utils.cancel import NEVER, CancelToken

log = logging.getLogger(__name__)

ALL_TYPES = tuple(FileType)


@dataclass
class RecoveryScanSummary:
    scan_id: int
    mode: str
    status: str  # completed / cancelled / failed
    candidates: int
    by_status: dict[str, int] = field(default_factory=dict)
    stats: dict[str, object] = field(default_factory=dict)
    error: str | None = None


class RecoveryService:
    def __init__(self, repo: Repository, config: AppConfig, scans: ScanService) -> None:
        self.repo = repo
        self.config = config
        self.scans = scans

    def _source_row(self, case_id: int, source_id: int):
        require_authorized_case(self.repo, case_id)
        row = self.repo.one("SELECT * FROM sources WHERE id=? AND case_id=?", (source_id, case_id))
        if row is None or row["source_type"] != "disk_image":
            raise SourceError("Disk-image source not found for this case.")
        return row

    @staticmethod
    def _open(row) -> DiskImageSource:
        src = DiskImageSource(row["source_path"])
        if src.size != row["source_size"]:
            src.close()
            raise SourceError("Image size differs from the registered source; register it again.")
        return src

    # ------------------------------------------------------------ device analysis
    def device_analysis(self, case_id: int, source_id: int) -> AnalysisReport:
        row = self._source_row(case_id, source_id)
        with self._open(row) as src:
            report = analyze_image(open_layout(src))
        self.repo.audit(case_id, "device_analysis", self.config.operator_name,
                        {"source_id": source_id, "allocation": report.allocation,
                         "capabilities": {c.method: c.available for c in report.capabilities}})
        return report

    # --------------------------------------------------------------------- scans
    def quick_scan(self, case_id: int, source_id: int, *, progress: Callable[[str], None] | None = None,
                   on_candidate: Callable[[dict], None] | None = None, cancel: CancelToken = NEVER) -> RecoveryScanSummary:
        settings = self.scans.carve_settings(ALL_TYPES)

        def run(src, layout, store, prefix):
            stats = MetadataRecoveryEngine(settings).scan(src, layout, store, source_label=label(src), id_prefix=prefix,
                                                         cancel=cancel, progress=progress)
            return asdict(stats)

        return self._run(case_id, source_id, "quick_scan", {"mode": "quick_scan"}, run, on_candidate)

    def deep_scan(self, case_id: int, source_id: int, file_types: tuple[FileType, ...] = ALL_TYPES, *,
                  include_unmapped: bool = True, progress: Callable[[CarveProgress], None] | None = None,
                  on_candidate: Callable[[dict], None] | None = None, cancel: CancelToken = NEVER) -> RecoveryScanSummary:
        settings = self.scans.carve_settings(file_types)
        params = {"mode": "deep_scan", "file_types": [t.value for t in file_types], "include_unmapped": include_unmapped,
                  "chunk_size": settings.chunk_size}

        def run(src, layout, store, prefix):
            stats = DeepScanEngine(settings).scan(src, layout, store, include_unmapped=include_unmapped,
                                                  source_label=label(src), id_prefix=prefix, progress=progress,
                                                  cancel=cancel)
            return asdict(stats)

        return self._run(case_id, source_id, "deep_scan", params, run, on_candidate)

    def _run(self, case_id: int, source_id: int, mode: str, params: dict, run, on_candidate) -> RecoveryScanSummary:
        row = self._source_row(case_id, source_id)
        with self.repo.transaction() as conn:
            cur = conn.execute(
                """INSERT INTO scans(case_id, source_id, scan_type, engine_version, parameters_json, status, started_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (case_id, source_id, mode, ENGINE_VERSION, json.dumps(params), "running", utc_now()))
            scan_id = int(cur.lastrowid)
            self.repo.add_audit(conn, case_id, f"{mode}_started", self.config.operator_name,
                                {"scan_id": scan_id, "source_id": source_id, **params})
        status, error, stats = "failed", None, {}
        count = 0
        ids: dict[str, int] = {}
        try:
            with self._open(row) as src, self.repo.finding_writer(scan_id) as writer:
                layout = open_layout(src)

                def store(c: RecoveryCandidate) -> None:
                    nonlocal count
                    fid = writer.add_candidate(c, duplicate_of=ids.get(c.duplicate_of) if c.duplicate_of else None)
                    ids[c.recovery_id] = fid
                    count += 1
                    if on_candidate:
                        on_candidate({"id": fid, **c.to_dict()})

                stats = run(src, layout, store, f"REC-{scan_id}-")
            status = "completed"
        except OperationCancelled:
            status = "cancelled"
        except RecoverXError as exc:
            error = str(exc)
        except Exception as exc:  # record and report; never crash the caller's thread
            log.exception("recovery scan failed", extra={"fields": {"scan_id": scan_id}})
            error = f"Unexpected error: {exc}"
        by_status = {r["recovery_status"]: r["n"] for r in self.repo.query(
            "SELECT recovery_status, COUNT(*) n FROM findings WHERE scan_id=? GROUP BY recovery_status", (scan_id,))}
        with self.repo.transaction() as conn:
            conn.execute(
                """UPDATE scans SET status=?, completed_at=?, bytes_scanned=?, findings_count=?, rejected_signatures=?,
                   embedded_skipped=?, error_message=?, stats_json=? WHERE id=?""",
                (status, utc_now(), int(stats.get("bytes_scanned", 0) or 0), count,
                 int(stats.get("rejected_signatures", 0) or 0), int(stats.get("embedded_skipped", 0) or 0), error,
                 json.dumps(stats, default=str), scan_id))
            self.repo.add_audit(conn, case_id, f"{mode}_{status}", self.config.operator_name,
                                {"scan_id": scan_id, "candidates": count, "by_status": by_status, "error": error})
        return RecoveryScanSummary(scan_id, mode, status, count, by_status, stats, error)

    def candidates(self, scan_id: int) -> list[dict]:
        return [dict(r) for r in self.repo.query(
            "SELECT * FROM findings WHERE scan_id=? ORDER BY recovery_id, id", (scan_id,))]


def label(src: DiskImageSource) -> str:
    return src.path.name
