"""Disk-image registration (hash, layout, feasibility) and carving scans."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from recoverx import ENGINE_VERSION
from recoverx.analysis.feasibility import FeasibilityAssessment, assess_disk_image, sample_source
from recoverx.core.config import AppConfig
from recoverx.core.errors import OperationCancelled, RecoverXError, SourceError
from recoverx.database.repository import Repository, utc_now
from recoverx.engines.carving.carver import (
    CarvedCandidate, CarveProgress, CarveSettings, CarveStats, SignatureCarver,
)
from recoverx.engines.carving.types import FileType
from recoverx.engines.filesystem.partition_analyzer import analyze_partitions
from recoverx.security.authorization import require_authorized_case
from recoverx.services import source_identity
from recoverx.services.session import close_interrupted
from recoverx.sources.base import ByteSource, ExtentSource, SliceSource
from recoverx.sources.disk_image import DiskImageSource
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.utils.hashing import sha256_source

log = logging.getLogger(__name__)


def finding_source(image: ByteSource, row: dict) -> ByteSource:
    """The finding's content inside ``image``: its extents when recorded (filesystem layouts), else offset+size."""
    raw = row.get("extents_json")
    if raw:
        return ExtentSource(image, [(int(o), int(n)) for o, n in json.loads(raw)])
    return SliceSource(image, row["source_offset"], row["file_size"])


@dataclass
class SourceRecord:
    id: int
    case_id: int
    source_path: str
    source_size: int
    source_hash: str
    filesystem_type: str | None
    partition_scheme: str | None
    feasibility: FeasibilityAssessment
    partitions: list[dict]
    notes: list[str]
    container_warning: str | None


@dataclass
class ScanSummary:
    scan_id: int
    status: str  # completed / cancelled / failed
    bytes_scanned: int
    findings: int
    rejected_signatures: int
    embedded_skipped: int
    by_status: dict[str, int]
    error: str | None = None


@dataclass
class RegisterProgress:
    stage: str
    done: int
    total: int


class ScanService:
    def __init__(self, repo: Repository, config: AppConfig) -> None:
        self.repo = repo
        self.config = config
        close_interrupted(repo)

    # ------------------------------------------------------------ sources
    def register_image_source(
        self,
        case_id: int,
        image_path: str | Path,
        *,
        progress: Callable[[RegisterProgress], None] | None = None,
        cancel: CancelToken = NEVER,
    ) -> SourceRecord:
        require_authorized_case(self.repo, case_id)
        with DiskImageSource(image_path) as src:
            meta = src.metadata()
            if progress:
                progress(RegisterProgress("Analyzing layout", 0, src.size))
            parts = analyze_partitions(src)
            stats = sample_source(src, cancel=cancel)
            feas = assess_disk_image(src.size, parts, stats, meta.container_warning)
            digest = sha256_source(
                src, progress=(lambda d, t: progress(RegisterProgress("Hashing source (SHA-256)", d, t))) if progress else None,
                cancel=cancel)
            identity = source_identity.fingerprint(src)
        fs = ", ".join(parts.filesystems) or None
        partitions = [asdict(p) for p in parts.partitions]
        metadata = {
            "modified_utc": meta.modified_utc, "read_only_attribute": meta.read_only_attribute,
            "container_warning": meta.container_warning, "partitions": partitions, "partition_notes": parts.notes,
            "feasibility": {"label": feas.label.value, "reasons": feas.reasons, "factors": feas.factors},
        }
        with self.repo.transaction() as conn:
            cur = conn.execute(
                """INSERT INTO sources(case_id, source_type, source_path, source_size, source_hash, filesystem_type,
                   partition_scheme, feasibility_label, metadata_json, created_at, fingerprint_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (case_id, "disk_image", str(Path(image_path).resolve()), meta.size_bytes, digest, fs, parts.scheme,
                 feas.label.value, json.dumps(metadata), utc_now(), json.dumps(identity)),
            )
            sid = int(cur.lastrowid)
            self.repo.add_audit(conn, case_id, "source_registered", self.config.operator_name,
                                {"source_id": sid, "path": str(image_path), "size": meta.size_bytes, "sha256": digest,
                                 "feasibility": feas.label.value})
        return SourceRecord(sid, case_id, str(image_path), meta.size_bytes, digest, fs, parts.scheme, feas, partitions,
                            parts.notes, meta.container_warning)

    def list_sources(self, case_id: int) -> list[dict]:
        return [dict(r) for r in self.repo.query("SELECT * FROM sources WHERE case_id=? ORDER BY id DESC", (case_id,))]

    # -------------------------------------------------------------- scans
    def carve_settings(self, file_types: tuple[FileType, ...]) -> CarveSettings:
        c = self.config
        return CarveSettings(
            file_types=file_types, chunk_size=c.chunk_size,
            max_bytes={FileType.JPEG: c.jpeg_max_bytes, FileType.PNG: c.png_max_bytes, FileType.PDF: c.pdf_max_bytes,
                       FileType.ZIP: c.zip_max_bytes, FileType.MP4: c.mp4_max_bytes, FileType.WAV: c.wav_max_bytes},
            pdf_update_lookahead=c.pdf_update_lookahead, max_decode_bytes=c.max_decode_bytes,
        )

    def run_carve_scan(
        self,
        case_id: int,
        source_id: int,
        file_types: tuple[FileType, ...],
        *,
        progress: Callable[[CarveProgress], None] | None = None,
        on_finding: Callable[[dict], None] | None = None,
        cancel: CancelToken = NEVER,
    ) -> ScanSummary:
        require_authorized_case(self.repo, case_id)
        src_row = self.repo.one("SELECT * FROM sources WHERE id=? AND case_id=?", (source_id, case_id))
        if src_row is None or src_row["source_type"] != "disk_image":
            raise SourceError("Disk-image source not found for this case.")
        settings = self.carve_settings(file_types)
        params = {"file_types": [t.value for t in file_types], "chunk_size": settings.chunk_size,
                  "max_bytes": {k.value: v for k, v in settings.max_bytes.items()},
                  "pdf_update_lookahead": settings.pdf_update_lookahead, "max_decode_bytes": settings.max_decode_bytes}
        with self.repo.transaction() as conn:
            cur = conn.execute(
                """INSERT INTO scans(case_id, source_id, scan_type, engine_version, parameters_json, status, started_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (case_id, source_id, "signature_carving", ENGINE_VERSION, json.dumps(params), "running", utc_now()),
            )
            scan_id = int(cur.lastrowid)
            self.repo.add_audit(conn, case_id, "scan_started", self.config.operator_name, {"scan_id": scan_id, **params})

        status, error, stats = "failed", None, CarveStats()
        count = 0
        index_to_id: dict[int, int] = {}
        try:
            with DiskImageSource(src_row["source_path"]) as src, self.repo.finding_writer(scan_id) as writer:
                source_identity.verify(self.repo, src_row, src, cancel=cancel)

                def store(c: CarvedCandidate) -> None:
                    nonlocal count
                    name = f"rx_s{scan_id}_{c.offset:012X}.{c.file_type.extension}"
                    fid = writer.add(
                        filename=name, extension=c.file_type.extension, file_type=c.file_type.value, offset=c.offset,
                        size=c.length, status=c.validation.status.value, detail=c.validation.summary(),
                        end_found=c.boundary.end_found,
                        duplicate_of=index_to_id.get(c.duplicate_of_index) if c.duplicate_of_index is not None else None,
                        content_hash=c.sha256)
                    index_to_id[c.index] = fid
                    count += 1
                    if on_finding:
                        on_finding({"id": fid, "filename": name, "file_type": c.file_type.value, "offset": c.offset,
                                    "size": c.length, "status": c.validation.status.value})

                SignatureCarver(settings).carve(src, store, progress=progress, cancel=cancel, stats=stats)
            status = "completed"
        except OperationCancelled:
            status = "cancelled"
        except RecoverXError as exc:
            error = str(exc)
        except Exception as exc:  # never crash the UI; record and report
            log.exception("scan failed", extra={"fields": {"scan_id": scan_id}})
            error = f"Unexpected error: {exc}"

        by_status = {r["validation_status"]: r["n"] for r in self.repo.query(
            "SELECT validation_status, COUNT(*) n FROM findings WHERE scan_id=? GROUP BY validation_status", (scan_id,))}
        bytes_scanned = stats.bytes_scanned
        with self.repo.transaction() as conn:
            conn.execute(
                """UPDATE scans SET status=?, completed_at=?, bytes_scanned=?, findings_count=?, rejected_signatures=?,
                   embedded_skipped=?, error_message=? WHERE id=?""",
                (status, utc_now(), bytes_scanned, count, stats.rejected_signatures,
                 stats.embedded_skipped, error, scan_id),
            )
            self.repo.add_audit(conn, case_id, f"scan_{status}", self.config.operator_name,
                                {"scan_id": scan_id, "findings": count, "error": error})
        return ScanSummary(scan_id, status, bytes_scanned, count, stats.rejected_signatures,
                           stats.embedded_skipped, by_status, error)

    def list_scans(self, case_id: int | None = None) -> list[dict]:
        sql = """SELECT s.*, c.case_number, src.source_path FROM scans s JOIN cases c ON c.id=s.case_id
                 JOIN sources src ON src.id=s.source_id"""
        if case_id is None:
            return [dict(r) for r in self.repo.query(sql + " ORDER BY s.id DESC")]
        return [dict(r) for r in self.repo.query(sql + " WHERE s.case_id=? ORDER BY s.id DESC", (case_id,))]

    def findings(self, scan_id: int) -> list[dict]:
        return [dict(r) for r in self.repo.query("SELECT * FROM findings WHERE scan_id=? ORDER BY source_offset", (scan_id,))]

    def read_finding_bytes(self, finding_id: int, limit: int) -> tuple[dict, bytes | None]:
        """Bytes for a safe preview, or ``None`` when larger than ``limit``."""
        row = self.repo.one(
            """SELECT f.*, src.source_path FROM findings f JOIN scans s ON s.id=f.scan_id
               JOIN sources src ON src.id=s.source_id WHERE f.id=?""", (finding_id,))
        if row is None:
            raise RecoverXError("Finding not found.")
        if row["file_size"] > limit or not row["content_hash"]:
            return dict(row), None
        with DiskImageSource(row["source_path"]) as src:
            return dict(row), finding_source(src, dict(row)).read_at(0, row["file_size"])
