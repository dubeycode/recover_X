"""Data access. Every query is parameterized; each call uses its own connection,
so the repository is safe to use from worker threads."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from recoverx.database.schema import migrate

if TYPE_CHECKING:
    from recoverx.engines.recovery.model import RecoveryCandidate


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Repository:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            migrate(conn)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    # ---------------------------------------------------------------- generic
    def query(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self.connect() as conn:
            return conn.execute(sql, params).fetchall()

    def one(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        with self.connect() as conn:
            return conn.execute(sql, params).fetchone()

    # ------------------------------------------------------------------ audit
    @staticmethod
    def add_audit(conn: sqlite3.Connection, case_id: int | None, action: str, actor: str, details: dict[str, Any]) -> None:
        conn.execute(
            "INSERT INTO audit_logs(case_id, action, actor, timestamp, details_json) VALUES (?,?,?,?,?)",
            (case_id, action, actor, utc_now(), json.dumps(details, default=str)),
        )

    def audit(self, case_id: int | None, action: str, actor: str, details: dict[str, Any] | None = None) -> None:
        with self.transaction() as conn:
            self.add_audit(conn, case_id, action, actor, details or {})

    def ensure_operator(self, username: str) -> None:
        with self.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO operators(username, created_at) VALUES (?, ?)", (username, utc_now()))

    # --------------------------------------------------------------- findings
    @contextmanager
    def finding_writer(self, scan_id: int) -> Iterator["FindingWriter"]:
        with self.connect() as conn:
            writer = FindingWriter(conn, scan_id)
            try:
                yield writer
            finally:
                writer.flush()


class FindingWriter:
    """Holds one connection for a scan's lifetime and commits in small batches,
    so partial results survive cancellation or a crash."""

    BATCH = 50

    def __init__(self, conn: sqlite3.Connection, scan_id: int) -> None:
        self.conn = conn
        self.scan_id = scan_id
        self._pending = 0
        self.conn.execute("BEGIN")

    def add(self, *, filename: str, extension: str, file_type: str, offset: int, size: int, status: str,
            detail: str, end_found: bool, duplicate_of: int | None, content_hash: str) -> int:
        cur = self.conn.execute(
            """INSERT INTO findings(scan_id, filename, extension, file_type, source_offset, file_size,
               validation_status, validation_detail, end_marker_found, duplicate_of, content_hash, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (self.scan_id, filename, extension, file_type, offset, size, status, detail, int(end_found),
             duplicate_of, content_hash, utc_now()),
        )
        self._pending += 1
        if self._pending >= self.BATCH:
            self.flush()
            self.conn.execute("BEGIN")
        return int(cur.lastrowid)

    def add_candidate(self, c: "RecoveryCandidate", *, duplicate_of: int | None = None) -> int:
        """Store a recovery-engine candidate with every field of the result model."""
        cur = self.conn.execute(
            """INSERT INTO findings(scan_id, filename, extension, file_type, source_offset, file_size,
               validation_status, validation_detail, end_marker_found, duplicate_of, content_hash, created_at,
               recovery_id, original_name, original_path, recovery_method, allocation_status, confidence,
               completeness, recovery_status, preview_available, failure_reason, storage_source, extents_json,
               metadata_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (self.scan_id, c.generated_name, c.extension, c.file_type,
             c.byte_offset if c.byte_offset is not None else -1, c.estimated_size,
             c.validation_status.value if c.validation_status else "not_validated", c.validation_detail,
             int(c.end_found), duplicate_of, c.sha256 or "", utc_now(), c.recovery_id, c.original_name,
             c.original_path, c.recovery_method.value, c.allocation_status.value, c.confidence.value,
             c.completeness.value, c.recovery_status.value, int(c.preview_available), c.failure_reason,
             c.storage_source, json.dumps(c.extents) if c.extents else None, json.dumps(c.metadata, default=str)),
        )
        self._pending += 1
        if self._pending >= self.BATCH:
            self.flush()
            self.conn.execute("BEGIN")
        return int(cur.lastrowid)

    def flush(self) -> None:
        if self.conn.in_transaction:
            self.conn.execute("COMMIT")
        self._pending = 0
