"""Case creation, authorization capture and listing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from recoverx.core.errors import AuthorizationError, RecoverXError
from recoverx.database.repository import Repository, utc_now


@dataclass
class Case:
    id: int
    case_number: str
    customer_reference: str
    device_reference: str
    authorization_status: str
    authorized_by: str | None
    authorization_scope: str | None
    case_status: str
    operator_notes: str
    created_at: str

    @property
    def is_authorized(self) -> bool:
        return self.authorization_status == "authorized" and self.case_status == "open"

    @property
    def title(self) -> str:
        return f"{self.case_number} - {self.customer_reference}"


def _case(row) -> Case:
    return Case(**{k: row[k] for k in Case.__dataclass_fields__})


class CaseService:
    def __init__(self, repo: Repository, operator: str) -> None:
        self.repo = repo
        self.operator = operator
        repo.ensure_operator(operator)

    def create_case(
        self,
        *,
        customer_reference: str,
        device_reference: str,
        authorized_by: str,
        authorization_scope: str,
        owner_authorization_confirmed: bool,
        operator_notes: str = "",
    ) -> Case:
        customer_reference = customer_reference.strip()
        authorized_by = authorized_by.strip()
        authorization_scope = authorization_scope.strip()
        if not customer_reference:
            raise RecoverXError("Customer reference is required.")
        if not owner_authorization_confirmed:
            raise AuthorizationError("A case cannot be created without confirming the owner's authorization.")
        if not authorized_by or not authorization_scope:
            raise AuthorizationError("Record who authorized the work and the permitted scope.")
        now = utc_now()
        day = datetime.now(timezone.utc).strftime("%Y%m%d")
        with self.repo.transaction() as conn:
            n = conn.execute("SELECT COUNT(*) FROM cases WHERE case_number LIKE ?", (f"RX-{day}-%",)).fetchone()[0]
            number = f"RX-{day}-{n + 1:04d}"
            cur = conn.execute(
                """INSERT INTO cases(case_number, customer_reference, device_reference, authorization_status,
                   authorized_by, authorization_scope, authorization_recorded_at, operator_notes, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (number, customer_reference[:200], device_reference.strip()[:200], "authorized", authorized_by[:200],
                 authorization_scope[:2000], now, operator_notes[:5000], now, now),
            )
            case_id = int(cur.lastrowid)
            self.repo.add_audit(conn, case_id, "case_created", self.operator, {"case_number": number})
            self.repo.add_audit(conn, case_id, "authorization_recorded", self.operator,
                                {"authorized_by": authorized_by, "scope": authorization_scope})
        return self.get(case_id)

    def get(self, case_id: int) -> Case:
        row = self.repo.one("SELECT * FROM cases WHERE id = ?", (case_id,))
        if row is None:
            raise RecoverXError(f"Case {case_id} not found.")
        return _case(row)

    def list_cases(self) -> list[Case]:
        return [_case(r) for r in self.repo.query("SELECT * FROM cases ORDER BY id DESC")]

    def close_case(self, case_id: int) -> None:
        with self.repo.transaction() as conn:
            conn.execute("UPDATE cases SET case_status='closed', updated_at=? WHERE id=?", (utc_now(), case_id))
            self.repo.add_audit(conn, case_id, "case_closed", self.operator, {})

    def dashboard_counts(self) -> dict[str, int]:
        r = self.repo.one(
            """SELECT
                 (SELECT COUNT(*) FROM cases) AS cases,
                 (SELECT COUNT(*) FROM cases WHERE case_status='open') AS open_cases,
                 (SELECT COUNT(*) FROM scans WHERE status='completed') AS completed_scans,
                 (SELECT COUNT(*) FROM findings) AS findings,
                 (SELECT COUNT(*) FROM findings WHERE validation_status='validated') AS validated,
                 (SELECT COUNT(*) FROM sources) AS sources,
                 (SELECT COUNT(*) FROM exports) AS exports"""
        )
        return dict(r) if r else {}

    def recent_activity(self, limit: int = 15) -> list[dict]:
        rows = self.repo.query(
            """SELECT a.timestamp, a.action, a.actor, c.case_number FROM audit_logs a
               LEFT JOIN cases c ON c.id = a.case_id ORDER BY a.id DESC LIMIT ?""", (limit,))
        return [dict(r) for r in rows]

    def audit_trail(self, case_id: int) -> list[dict]:
        return [dict(r) for r in self.repo.query(
            "SELECT timestamp, action, actor, details_json FROM audit_logs WHERE case_id=? ORDER BY id", (case_id,))]
