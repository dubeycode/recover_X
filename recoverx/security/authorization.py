"""Authorization gate used by every service that touches customer data.

RecoverX records the operator's declaration that the owner authorized the
work (who authorized it and the permitted scope). It cannot verify ownership
itself; the declaration and every subsequent action are kept in the
append-only audit log.
"""

from __future__ import annotations

from recoverx.core.errors import AuthorizationError
from recoverx.database.repository import Repository


def require_authorized_case(repo: Repository, case_id: int) -> None:
    row = repo.one("SELECT authorization_status, case_status FROM cases WHERE id = ?", (case_id,))
    if row is None:
        raise AuthorizationError(f"Case {case_id} does not exist.")
    if row["authorization_status"] != "authorized":
        raise AuthorizationError("This case has no recorded owner authorization. Record authorization before analysis.")
    if row["case_status"] != "open":
        raise AuthorizationError("This case is closed.")
