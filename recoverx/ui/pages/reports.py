"""Reports: generate HTML / PDF / CSV case reports and list earlier ones."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtWidgets import QCheckBox, QFileDialog, QHBoxLayout, QMessageBox, QPushButton

from recoverx.services.report_service import ReportResult
from recoverx.ui.context import AppContext
from recoverx.ui.widgets import Banner, Card, Page, fill_table, item, make_table, muted
from recoverx.ui.workers import Task, start_task


class ReportsPage(Page):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__("Reports", "Case reports list what was examined, the methods used, what was found and validated, "
                                    "what was exported, and the technical limitations.")
        self.ctx = ctx
        self.task: Task | None = None
        self.dest: Path | None = None
        self.body.addWidget(Banner(
            "Reports contain case details, file hashes and paths, but no recovered file contents. "
            "Observed facts and interpretations are listed separately.", info=True))

        card = Card("Generate report for the active case")
        fmts = QHBoxLayout()
        self.fmt = {"html": QCheckBox("HTML"), "pdf": QCheckBox("PDF"), "csv": QCheckBox("CSV (findings, exports, audit)")}
        for cb in self.fmt.values():
            cb.setChecked(True)
            fmts.addWidget(cb)
        fmts.addStretch(1)
        card.layout_.addLayout(fmts)
        row = QHBoxLayout()
        self.dest_btn = QPushButton("Choose folder…")
        self.dest_btn.clicked.connect(self.choose_dest)
        self.gen_btn = QPushButton("Generate report")
        self.gen_btn.setObjectName("Primary")
        self.gen_btn.clicked.connect(self.generate)
        self.open_btn = QPushButton("Open last report folder")
        self.open_btn.setEnabled(False)
        self.open_btn.clicked.connect(lambda: self._last and os.startfile(self._last))  # noqa: S606
        row.addWidget(self.dest_btn)
        row.addWidget(self.gen_btn)
        row.addWidget(self.open_btn)
        row.addStretch(1)
        card.layout_.addLayout(row)
        self.dest_lbl = muted("")
        card.layout_.addWidget(self.dest_lbl)
        self.body.addWidget(card)

        hist = Card("Reports generated for this case")
        self.table = make_table(["Generated (UTC)", "Format", "File", "SHA-256", "By"])
        hist.layout_.addWidget(self.table)
        self.body.addWidget(hist, 1)
        self._last: Path | None = None

    def refresh(self) -> None:
        dest = self.dest or self.ctx.reports.default_destination()
        self.dest_lbl.setText(f"Destination: {dest}")
        case = self.ctx.active_case
        rows = self.ctx.reports.list_reports(case.id) if case else []
        fill_table(self.table, [[item(r["generated_at"].replace("T", " ")[:19]), item(r["report_format"].upper()),
                                 item(r["file_path"]), item(r["sha256"]), item(r["generated_by"])] for r in rows])

    def choose_dest(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Report destination")
        if d:
            self.dest = Path(d)
            self.refresh()

    def generate(self) -> None:
        case = self.ctx.active_case
        if case is None:
            QMessageBox.information(self, "Reports", "Select a case first.")
            return
        formats = tuple(k for k, cb in self.fmt.items() if cb.isChecked())
        if not formats:
            QMessageBox.information(self, "Reports", "Select at least one format.")
            return
        dest = self.dest or self.ctx.reports.default_destination()

        def done(r: ReportResult) -> None:
            self._last = r.folder
            self.open_btn.setEnabled(True)
            msg = f"Report written to {r.folder}\n\n" + "\n".join(p.name for _, p, _ in r.files)
            if r.errors:
                msg += "\n\nProblems:\n" + "\n".join(r.errors)
            QMessageBox.information(self, "Reports", msg)
            self.ctx.data_changed.emit()
            self.refresh()

        def finished() -> None:
            self.task = None
            self.gen_btn.setEnabled(True)

        self.gen_btn.setEnabled(False)
        self.task = start_task(lambda p, c: self.ctx.reports.generate(case.id, dest, formats), on_result=done,
                               on_error=lambda e: QMessageBox.warning(self, "Report failed", e), on_done=finished)
