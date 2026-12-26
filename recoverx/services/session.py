"""Scan sessions: allowed states, their storage, checkpoints, and closing what a crash left open.

``scans.status`` keeps the four values older versions know. ``scans.session_state`` is the precise state.
"""

from __future__ import annotations

import json
import logging
from enum import Enum

from recoverx.database.repository import Repository, utc_now
from recoverx.utils.process import is_running, own_identity

log = logging.getLogger(__name__)


class SessionState(str, Enum):
    CREATED = "CREATED"
    VALIDATING_SOURCE = "VALIDATING_SOURCE"
    READY = "READY"
    SCANNING = "SCANNING"
    PAUSED = "PAUSED"
    SCAN_COMPLETED = "SCAN_COMPLETED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"
    INTERRUPTED = "INTERRUPTED"  # the program ended during the scan


S = SessionState
_STOPS = {S.CANCELLED, S.FAILED, S.INTERRUPTED}
TRANSITIONS: dict[SessionState, set[SessionState]] = {
    S.CREATED: {S.VALIDATING_SOURCE} | _STOPS,
    S.VALIDATING_SOURCE: {S.READY, S.PAUSED} | _STOPS,
    S.READY: {S.SCANNING} | _STOPS,
    S.SCANNING: {S.PAUSED, S.SCAN_COMPLETED} | _STOPS,
    S.PAUSED: {S.SCANNING, S.VALIDATING_SOURCE} | _STOPS,
    S.SCAN_COMPLETED: set(),
    # a stopped scan with a checkpoint can be continued, which checks the source again
    S.CANCELLED: {S.VALIDATING_SOURCE},
    S.INTERRUPTED: {S.VALIDATING_SOURCE},
    S.FAILED: {S.VALIDATING_SOURCE},
}
_STATUS = {S.SCAN_COMPLETED: "completed", S.CANCELLED: "cancelled", S.FAILED: "failed", S.INTERRUPTED: "failed"}
INTERRUPTED_MESSAGE = "Interrupted: RecoverX was closed or stopped working during this scan."


def status_of(state: SessionState) -> str:
    return _STATUS.get(state, "running")


class ScanSession:
    """State of one scan in the database. Only allowed transitions are accepted."""

    def __init__(self, repo: Repository, scan_id: int, state: SessionState) -> None:
        self.repo = repo
        self.scan_id = scan_id
        self.state = state

    def move(self, new: SessionState) -> None:
        if new is self.state:
            return
        if new not in TRANSITIONS[self.state]:
            raise RuntimeError(f"scan {self.scan_id}: {self.state.value} -> {new.value} is not allowed")
        self.state = new
        with self.repo.transaction() as conn:
            conn.execute("UPDATE scans SET session_state=?, status=?, owner=? WHERE id=?",
                         (new.value, status_of(new), own_identity() if status_of(new) == "running" else None,
                          self.scan_id))

    def on_pause(self, paused: bool) -> None:
        """Hook for ``CancelToken.on_pause``: runs in the worker's thread."""
        if paused:
            self._before_pause = self.state
            self.move(S.PAUSED)
        else:
            self.move(self._before_pause)

    # ---------------------------------------------------------------- checkpoints
    def save_checkpoint(self, state: dict[str, object]) -> None:
        with self.repo.transaction() as conn:
            conn.execute("INSERT INTO scan_checkpoints(scan_id, state_json, updated_at) VALUES (?,?,?) "
                         "ON CONFLICT(scan_id) DO UPDATE SET state_json=excluded.state_json, "
                         "updated_at=excluded.updated_at", (self.scan_id, json.dumps(state), utc_now()))

    def drop_checkpoint(self) -> None:
        with self.repo.transaction() as conn:
            conn.execute("DELETE FROM scan_checkpoints WHERE scan_id=?", (self.scan_id,))


def load_checkpoint(repo: Repository, scan_id: int) -> dict | None:
    row = repo.one("SELECT state_json FROM scan_checkpoints WHERE scan_id=?", (scan_id,))
    return json.loads(row["state_json"]) if row else None


def close_interrupted(repo: Repository) -> int:
    """Mark scans as interrupted whose program no longer runs. Scans of another running RecoverX are left alone."""
    stale = [r for r in repo.query("SELECT id, case_id, owner FROM scans WHERE status='running'")
             if not is_running(r["owner"])]
    if not stale:
        return 0
    with repo.transaction() as conn:
        for r in stale:
            conn.execute(
                """UPDATE scans SET status='failed', session_state=?, owner=NULL, completed_at=?, error_message=?,
                   findings_count=(SELECT COUNT(*) FROM findings WHERE scan_id=scans.id) WHERE id=? AND status='running'""",
                (S.INTERRUPTED.value, utc_now(), INTERRUPTED_MESSAGE, r["id"]))
            repo.add_audit(conn, r["case_id"], "scan_interrupted", "system", {"scan_id": r["id"]})
    log.info("closed interrupted scans", extra={"fields": {"scans": [r["id"] for r in stale]}})
    return len(stale)
