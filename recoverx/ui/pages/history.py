"""Recovery History: every scan with engine version, plus the active case's audit trail."""

from __future__ import annotations

import json

from PySide6.QtWidgets import QHBoxLayout

from recoverx.ui.context import AppContext
from recoverx.ui.widgets import Card, Page, fill_table, human_size, item, make_table


class HistoryPage(Page):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__("Recovery History", "Scan history across all cases and the append-only audit trail of the active case.")
        self.ctx = ctx
        scans = Card("Scans")
        self.scans = make_table(["Scan", "Case", "Source", "Status", "Started (UTC)", "Completed (UTC)", "Scanned",
                                 "Candidates", "Rejected hits", "Engine", "Error"])
        self.scans.doubleClicked.connect(self._open_scan)
        scans.layout_.addWidget(self.scans)
        self.body.addWidget(scans, 3)
        row = QHBoxLayout()
        audit = Card("Audit trail (active case)")
        self.audit = make_table(["Time (UTC)", "Action", "Operator", "Details"])
        audit.layout_.addWidget(self.audit)
        row.addWidget(audit)
        self.body.addLayout(row, 2)

    def refresh(self) -> None:
        def ts(v: str | None) -> str:
            return (v or "").replace("T", " ")[:19]

        fill_table(self.scans, [
            [item(f"#{s['id']}", data=s["id"]), item(s["case_number"]), item(s["source_path"]),
             item(s["status"], status=s["status"]), item(ts(s["started_at"])), item(ts(s["completed_at"])),
             item(human_size(s["bytes_scanned"])), item(s["findings_count"]), item(s["rejected_signatures"]),
             item(s["engine_version"]), item(s["error_message"] or "")]
            for s in self.ctx.scans.list_scans()
        ])
        case = self.ctx.active_case
        rows = self.ctx.cases.audit_trail(case.id) if case else []
        fill_table(self.audit, [
            [item(ts(a["timestamp"])), item(a["action"]), item(a["actor"]),
             item(", ".join(f"{k}={v}" for k, v in json.loads(a["details_json"]).items()))]
            for a in reversed(rows)
        ])

    def _open_scan(self) -> None:
        r = self.scans.currentRow()
        if r >= 0:
            sid = self.scans.item(r, 0).data(256)  # Qt.UserRole
            self.ctx.navigate.emit("results", sid)
