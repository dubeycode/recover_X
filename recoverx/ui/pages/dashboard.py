"""Dashboard: real counts from the database only; device count only after a live check."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QPushButton

from recoverx import ENGINE_VERSION, __version__
from recoverx.adb.device_manager import DeviceState
from recoverx.database.schema import SCHEMA_VERSION
from recoverx.ui.context import AppContext
from recoverx.ui.widgets import Card, Page, StatCard, fill_table, item, make_table
from recoverx.ui.workers import start_task


class DashboardPage(Page):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__("Dashboard", "Overview of cases, scans and validated results recorded on this computer.")
        self.ctx = ctx
        grid = QGridLayout()
        grid.setSpacing(12)
        self.cards = {
            "cases": StatCard("Recovery cases"),
            "open_cases": StatCard("Open cases"),
            "completed_scans": StatCard("Completed scans"),
            "findings": StatCard("Candidates found"),
            "validated": StatCard("Validated files"),
            "exports": StatCard("Exported files"),
            "sources": StatCard("Storage sources"),
            "devices": StatCard("Authorized devices (live)"),
        }
        for i, card in enumerate(self.cards.values()):
            grid.addWidget(card, i // 4, i % 4)
        self.body.addLayout(grid)

        row = QHBoxLayout()
        activity = Card("Recent activity")
        self.activity = make_table(["Time (UTC)", "Case", "Action", "Operator"])
        activity.layout_.addWidget(self.activity)
        row.addWidget(activity, 3)

        status = Card("System status")
        self.status_lbl = QLabel()
        self.status_lbl.setWordWrap(True)
        status.layout_.addWidget(self.status_lbl)
        self.dev_btn = QPushButton("Check connected devices")
        self.dev_btn.clicked.connect(self.check_devices)
        status.layout_.addWidget(self.dev_btn)
        status.layout_.addStretch(1)
        row.addWidget(status, 2)
        self.body.addLayout(row, 1)

    def refresh(self) -> None:
        counts = self.ctx.cases.dashboard_counts()
        for key, card in self.cards.items():
            if key in counts:
                card.set(counts[key])
        fill_table(self.activity, [
            [item(a["timestamp"].replace("T", " ")[:19]), item(a["case_number"] or "-"), item(a["action"]), item(a["actor"])]
            for a in self.ctx.cases.recent_activity()
        ])
        adb = self.ctx.android.adb_location()
        self.status_lbl.setText(
            f"<b>RecoverX</b> {__version__} &nbsp;·&nbsp; engine {ENGINE_VERSION}<br>"
            f"Python {sys.version.split()[0]} &nbsp;·&nbsp; DB schema v{SCHEMA_VERSION}<br>"
            f"ADB: {adb if adb else '<span style=\"color:#e05d5d\">not found</span>'}<br>"
            f"Data folder: {self.ctx.config.data_dir}<br>"
            f"Processing: local only (no cloud upload)"
        )

    def check_devices(self) -> None:
        self.dev_btn.setEnabled(False)
        self.cards["devices"].set("…")

        def done(devs) -> None:
            self.cards["devices"].set(sum(1 for d in devs if d.state is DeviceState.AUTHORIZED))

        start_task(lambda p, c: self.ctx.android.list_devices(), on_result=done,
                   on_error=lambda e: self.cards["devices"].set("n/a"), on_done=lambda: self.dev_btn.setEnabled(True))
