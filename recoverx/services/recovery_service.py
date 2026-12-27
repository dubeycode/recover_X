"""Quick Scan, Deep Scan and Device Analysis on registered disk-image sources.

The UI (and any script) uses this service; it checks authorization, opens the
image read-only, runs the engine, stores every candidate with all result
fields, records scan statistics and writes the audit trail.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

from recoverx import ENGINE_VERSION
from recoverx.core.config import AppConfig
from recoverx.core.errors import OperationCancelled, RecoverXError, SessionError, SourceError
from recoverx.database.repository import Repository, utc_now
from recoverx.engines.carving.carver import CarveProgress, CarveSettings
from recoverx.engines.carving.types import FileType
from recoverx.engines.filesystem.volumes import SourceLayout, open_layout
from recoverx.engines.recovery.analysis import AnalysisReport, analyze_image
from recoverx.engines.recovery.deep_engine import DeepScanEngine, DeepScanStats
from recoverx.engines.recovery.metadata_engine import MetadataRecoveryEngine, MetadataScanStats
from recoverx.engines.recovery.model import RecoveryCandidate
from recoverx.security.authorization import require_authorized_case
from recoverx.services import source_identity
from recoverx.services.scan_service import ScanService
from recoverx.services.session import ScanSession, SessionState, load_checkpoint, status_of
from recoverx.sources.disk_image import DiskImageSource
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.utils.process import own_identity

log = logging.getLogger(__name__)

ALL_TYPES = tuple(FileType)
CHECKPOINT_SECONDS = 2.0  # at most this much work is repeated when a scan is continued


@dataclass
class _Job:
    """What an engine run needs."""

    src: DiskImageSource
    layout: SourceLayout
    store: Callable[[RecoveryCandidate], None]
    prefix: str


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

    # ------------------------------------------------------------ device analysis
    def device_analysis(self, case_id: int, source_id: int) -> AnalysisReport:
        row = self._source_row(case_id, source_id)
        with DiskImageSource(row["source_path"]) as src:
            source_identity.verify(self.repo, row, src)
            report = analyze_image(open_layout(src))
        self.repo.audit(case_id, "device_analysis", self.config.operator_name,
                        {"source_id": source_id, "allocation": report.allocation,
                         "capabilities": {c.method: c.available for c in report.capabilities}})
        return report

    # --------------------------------------------------------------------- scans
    def quick_scan(self, case_id: int, source_id: int, *, progress: Callable[[str], None] | None = None,
                   on_candidate: Callable[[dict], None] | None = None, cancel: CancelToken = NEVER) -> RecoveryScanSummary:
        settings = self.scans.carve_settings(ALL_TYPES)
        row = self._source_row(case_id, source_id)
        stats = MetadataScanStats()

        def run(job: _Job) -> None:
            MetadataRecoveryEngine(settings).scan(job.src, job.layout, job.store, source_label=label(job.src),
                                                  id_prefix=job.prefix, cancel=cancel, progress=progress, stats=stats)

        session = self._new_session(row, "quick_scan", {"mode": "quick_scan"})
        return self._run(row, session, "quick_scan", stats, run, on_candidate, progress, cancel)

    def _deep_params(self, file_types: tuple[FileType, ...], include_unmapped: bool, settings: CarveSettings) -> dict:
        """Everything that influences the result. A scan can only be continued with exactly the same values."""
        return {"mode": "deep_scan", "file_types": [t.value for t in file_types], "include_unmapped": include_unmapped,
                "chunk_size": settings.chunk_size, "max_bytes": {t.value: n for t, n in settings.max_bytes.items()},
                "pdf_update_lookahead": settings.pdf_update_lookahead, "max_decode_bytes": settings.max_decode_bytes,
                "rebuild_photos": settings.rebuild_photos}

    def deep_scan(self, case_id: int, source_id: int, file_types: tuple[FileType, ...] = ALL_TYPES, *,
                  include_unmapped: bool = True, progress: Callable[[CarveProgress], None] | None = None,
                  on_candidate: Callable[[dict], None] | None = None, cancel: CancelToken = NEVER) -> RecoveryScanSummary:
        row = self._source_row(case_id, source_id)
        params = self._deep_params(file_types, include_unmapped, self.scans.carve_settings(file_types))
        session = self._new_session(row, "deep_scan", params)
        return self._deep(row, session, file_types, include_unmapped, None, progress, on_candidate, cancel)

    def resumable_scan(self, case_id: int, source_id: int) -> dict | None:
        """The newest Deep Scan of the source, if it stopped early and can be continued."""
        row = self.repo.one("SELECT * FROM scans WHERE case_id=? AND source_id=? AND scan_type='deep_scan' "
                            "ORDER BY id DESC LIMIT 1", (case_id, source_id))
        if row is None or row["status"] == "running" or self._resume_problem(row):
            return None
        return dict(row)

    def _resume_problem(self, scan) -> str:
        if scan["session_state"] not in (SessionState.CANCELLED.value, SessionState.INTERRUPTED.value,
                                         SessionState.FAILED.value):
            return "This scan did not stop early."
        if load_checkpoint(self.repo, scan["id"]) is None:
            return "This scan has no saved position."
        if scan["engine_version"] != ENGINE_VERSION:
            return "This scan was made with another version of RecoverX."
        params = json.loads(scan["parameters_json"])
        types = tuple(FileType(t) for t in params["file_types"])
        if params != self._deep_params(types, params["include_unmapped"], self.scans.carve_settings(types)):
            return "The settings have changed since this scan was started."
        return ""

    def resume_scan(self, case_id: int, scan_id: int, *, progress: Callable[[CarveProgress], None] | None = None,
                    on_candidate: Callable[[dict], None] | None = None,
                    cancel: CancelToken = NEVER) -> RecoveryScanSummary:
        """Continue a Deep Scan that was cancelled or interrupted. Its results are kept and completed."""
        scan = self.repo.one("SELECT * FROM scans WHERE id=? AND case_id=?", (scan_id, case_id))
        if scan is None:
            raise SessionError("Scan not found for this case.")
        if scan["status"] == "running":
            raise SessionError("This scan is still running.")
        problem = self._resume_problem(scan)
        if problem:
            raise SessionError(problem, session_id=scan_id)
        row = self._source_row(case_id, scan["source_id"])
        params = json.loads(scan["parameters_json"])
        types = tuple(FileType(t) for t in params["file_types"])
        session = ScanSession(self.repo, scan_id, SessionState(scan["session_state"]))
        self.repo.audit(case_id, "deep_scan_resumed", self.config.operator_name, {"scan_id": scan_id})
        return self._deep(row, session, types, params["include_unmapped"], load_checkpoint(self.repo, scan_id),
                          progress, on_candidate, cancel)

    def _deep(self, row, session: ScanSession, file_types: tuple[FileType, ...], include_unmapped: bool,
              resume: dict | None, progress, on_candidate, cancel: CancelToken) -> RecoveryScanSummary:
        stats = DeepScanStats()
        saved_at = time.monotonic()
        known: dict[str, int] = {}
        if resume:
            done = int(resume["carve"]["candidates"])
            for index, r in enumerate(self.repo.query(
                    "SELECT content_hash FROM findings WHERE scan_id=? ORDER BY id LIMIT ?", (session.scan_id, done))):
                known.setdefault(r["content_hash"], index)

        def checkpoint(state: dict[str, object]) -> None:
            nonlocal saved_at
            if time.monotonic() - saved_at >= CHECKPOINT_SECONDS:
                session.save_checkpoint(state)
                saved_at = time.monotonic()

        def run(job: _Job) -> None:
            DeepScanEngine(self.scans.carve_settings(file_types)).scan(
                job.src, job.layout, job.store, include_unmapped=include_unmapped, source_label=label(job.src),
                id_prefix=job.prefix, progress=progress, cancel=cancel, stats=stats, on_checkpoint=checkpoint,
                resume=resume, known_hashes=known)

        def say(message: str) -> None:
            if progress:
                progress(CarveProgress(0, 0, 0, 0, message))

        return self._run(row, session, "deep_scan", stats, run, on_candidate, say, cancel)

    def _new_session(self, row, mode: str, params: dict) -> ScanSession:
        with self.repo.transaction() as conn:
            cur = conn.execute(
                """INSERT INTO scans(case_id, source_id, scan_type, engine_version, parameters_json, status, started_at,
                   session_state, owner) VALUES (?,?,?,?,?,?,?,?,?)""",
                (row["case_id"], row["id"], mode, ENGINE_VERSION, json.dumps(params), "running", utc_now(),
                 SessionState.CREATED.value, own_identity()))
            scan_id = int(cur.lastrowid)
            self.repo.add_audit(conn, row["case_id"], f"{mode}_started", self.config.operator_name,
                                {"scan_id": scan_id, "source_id": row["id"], **params})
        return ScanSession(self.repo, scan_id, SessionState.CREATED)

    def _run(self, row, session: ScanSession, mode: str, stats: MetadataScanStats | DeepScanStats,
             run: Callable[[_Job], None], on_candidate, say, cancel: CancelToken) -> RecoveryScanSummary:
        scan_id = session.scan_id
        end, error = SessionState.FAILED, None
        stored = {r["recovery_id"]: r["id"] for r in self.repo.query(
            "SELECT id, recovery_id FROM findings WHERE scan_id=?", (scan_id,))}  # empty unless continued
        if cancel is not NEVER:
            cancel.on_pause = session.on_pause
        try:
            session.move(SessionState.VALIDATING_SOURCE)
            with DiskImageSource(row["source_path"]) as src, self.repo.finding_writer(scan_id) as writer:
                source_identity.verify(self.repo, row, src, say=say, cancel=cancel)
                layout = open_layout(src)
                session.move(SessionState.READY)

                def store(c: RecoveryCandidate) -> None:
                    fid = stored.get(c.recovery_id)
                    if fid is None:  # else: found again after the last checkpoint of a continued scan
                        fid = writer.add_candidate(c, duplicate_of=stored.get(c.duplicate_of) if c.duplicate_of else None)
                        stored[c.recovery_id] = fid
                    if on_candidate:
                        on_candidate({"id": fid, **c.to_dict()})

                session.move(SessionState.SCANNING)
                run(_Job(src, layout, store, f"REC-{scan_id}-"))
            end = SessionState.SCAN_COMPLETED
        except OperationCancelled:
            end = SessionState.CANCELLED
        except RecoverXError as exc:
            error = str(exc)
            log.warning("scan stopped", extra={"fields": {"scan_id": scan_id, "code": exc.code, "details": exc.details}})
        except Exception as exc:  # record and report; never crash the caller's thread
            log.exception("recovery scan failed", extra={"fields": {"scan_id": scan_id}})
            error = f"Unexpected error: {exc}"
        finally:
            if cancel is not NEVER:
                cancel.on_pause = None
        return self._finish(row, session, mode, end, error, asdict(stats), len(stored))

    def _finish(self, row, session: ScanSession, mode: str, end: SessionState, error: str | None,
                stats: dict[str, object], count: int) -> RecoveryScanSummary:
        scan_id, status = session.scan_id, status_of(end)
        by_status = {r["recovery_status"]: r["n"] for r in self.repo.query(
            "SELECT recovery_status, COUNT(*) n FROM findings WHERE scan_id=? GROUP BY recovery_status", (scan_id,))}
        with self.repo.transaction() as conn:
            conn.execute(
                """UPDATE scans SET completed_at=?, bytes_scanned=?, findings_count=?, rejected_signatures=?,
                   embedded_skipped=?, error_message=?, stats_json=? WHERE id=?""",
                (utc_now(), int(stats.get("bytes_scanned", 0) or 0), count,
                 int(stats.get("rejected_signatures", 0) or 0), int(stats.get("embedded_skipped", 0) or 0), error,
                 json.dumps(stats, default=str), scan_id))
            self.repo.add_audit(conn, row["case_id"], f"{mode}_{status}", self.config.operator_name,
                                {"scan_id": scan_id, "candidates": count, "by_status": by_status, "error": error})
        session.move(end)
        if end is SessionState.SCAN_COMPLETED:
            session.drop_checkpoint()
        return RecoveryScanSummary(scan_id, mode, status, count, by_status, stats, error)

    def candidates(self, scan_id: int) -> list[dict]:
        return [dict(r) for r in self.repo.query(
            "SELECT * FROM findings WHERE scan_id=? ORDER BY recovery_id, id", (scan_id,))]


def label(src: DiskImageSource) -> str:
    return src.path.name
