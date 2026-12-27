"""Found files: review candidates, preview on request, export to a separate destination."""

from __future__ import annotations

import json
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QProgressBar, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from recoverx.core.errors import RecoverXError
from recoverx.engines.recovery.model import AllocationStatus, RecoveryMethod, RecoveryStatus
from recoverx.services.export_service import ExportSummary
from recoverx.ui.context import AppContext
from recoverx.ui.widgets import Banner, Card, DetailsToggle, Page, fill_table, human_size, item, local_time, make_table, muted, RichText
from recoverx.ui.workers import Task, start_task
from recoverx.validation.image_validator import render_thumbnail
from recoverx.validation.status import ValidationStatus

_SCAN_TYPES = {"quick_scan": "Quick scan", "deep_scan": "Deep scan", "signature_carving": "Carving (v0.3)"}


def _folder_link(path: str) -> str:
    """Clickable link that opens a local folder; plain text if the path is not absolute."""
    p = Path(path)
    if not p.is_absolute():
        return escape(path)
    return f"<a style='color:#e07b39' href='{escape(p.as_uri(), quote=True)}'>{escape(path)}</a>"


_COLS = ["", "Recovery ID", "Name", "Type", "Size", "Method", "Allocation", "Status", "Confidence", "Detail"]
_STATUS_STYLE = {"recoverable": "validated", "partially_recoverable": "partially_valid", "metadata_found": "incomplete",
                 "unrecoverable": "corrupted", "not_supported": "not_validated", "backup_available": "validated"}


_TECHNICAL_COLUMNS = (1, 5, 6, 8, 9)  # recovery ID, method, allocation, confidence, detail
_SIMPLE_FIELDS = {"File name", "Type", "Size", "Recovery status", "Complete / partial", "Problem"}


def status_of(r: dict) -> tuple[str, str]:
    """(filter key, label) - the six recovery statuses; scans before v0.4 only have a validation status."""
    if r.get("recovery_status"):
        return r["recovery_status"], RecoveryStatus(r["recovery_status"]).label
    v = ValidationStatus(r["validation_status"])
    return f"legacy:{v.value}", f"{v.label} (older scan, no allocation map)"


def _enum_label(enum, value) -> str:
    try:
        return enum(value).label
    except ValueError:
        return str(value or "")


class ResultsPage(Page):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__("Found files", "Tick the files you want and save them to another drive. Open important files "
                                        "yourself: no check can prove that a file is the original.")
        self.ctx = ctx
        self.rows: list[dict] = []
        self.task: Task | None = None
        self._pending_scan: int | None = None

        top = QHBoxLayout()
        self.scan_combo = QComboBox()
        self.scan_combo.currentIndexChanged.connect(self.load_findings)
        self.filter_combo = QComboBox()
        self.filter_combo.addItem("All files", None)
        self.filter_combo.currentIndexChanged.connect(self.load_findings)
        top.addWidget(self.scan_combo, 2)
        top.addWidget(self.filter_combo, 1)
        self.body.addLayout(top)
        self.empty_banner = Banner("", info=True)
        self.empty_banner.setVisible(False)
        self.empty_banner.label.setOpenExternalLinks(True)  # destination folders open in Explorer
        self.body.addWidget(self.empty_banner)
        self.scan_combo.setPlaceholderText("No scans yet")

        split = self.split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.table = make_table(_COLS)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        ll.addWidget(self.table)
        sel = QHBoxLayout()
        self.select_btns: list[QPushButton] = []
        for label, fn in (("Tick all good files", self.select_validated), ("Tick all", lambda: self._check_all(True)),
                          ("Clear", lambda: self._check_all(False))):
            b = QPushButton(label)
            b.clicked.connect(fn)
            sel.addWidget(b)
            self.select_btns.append(b)
        sel.addStretch(1)
        self.folders_chk = QCheckBox("Keep original folders")
        self.folders_chk.setChecked(True)
        self.folders_chk.setToolTip("Puts each file back into the folder it was in on the card, as far as the card still "
                                    "shows it. Files without a known folder are saved in a folder of their own.")
        sel.addWidget(self.folders_chk)
        self.export_btn = QPushButton("Save ticked files…")
        self.export_btn.setObjectName("Primary")
        self.export_btn.clicked.connect(self.export)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(lambda: self.task and self.task.cancel())
        sel.addWidget(self.export_btn)
        sel.addWidget(self.cancel_btn)
        ll.addLayout(sel)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        ll.addWidget(self.progress)
        self.summary = muted("")
        ll.addWidget(self.summary)
        split.addWidget(left)

        prev = Card()
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setWordWrap(True)
        self.image.setMinimumHeight(160)
        prev.layout_.addWidget(self.image, 2)
        self.preview_btn = QPushButton("Show picture")
        self.preview_btn.setToolTip("Pictures are shown only on request, to avoid displaying private content unnecessarily.")
        self.preview_btn.clicked.connect(self.preview)
        prev.layout_.addWidget(self.preview_btn)
        self.detail = RichText("Click a file to see more about it.")
        prev.layout_.addWidget(self.detail, 2)
        self.details_btn = DetailsToggle(label="technical details")
        self.details_btn.toggled.connect(self._show_technical)
        prev.layout_.addWidget(self.details_btn)
        split.addWidget(prev)
        split.setSizes([900, 420])
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 1)
        self.body.addWidget(split, 1)
        self.body.addStretch(0)
        self._show_technical(False)

    def _show_technical(self, on: bool) -> None:
        for col in _TECHNICAL_COLUMNS:
            self.table.setColumnHidden(col, not on)
        mode = QHeaderView.ResizeMode.Interactive if on else QHeaderView.ResizeMode.Stretch
        self.table.horizontalHeader().setSectionResizeMode(2, mode)  # the name takes the free space
        if on:
            self.table.setColumnWidth(2, 180)
        self._selection_changed()

    # ------------------------------------------------------------------ data
    def show_scan(self, scan_id: int | None) -> None:
        self._pending_scan = scan_id

    def refresh(self) -> None:
        case = self.ctx.active_case
        want = self._pending_scan if self._pending_scan is not None else self.scan_combo.currentData()
        self._pending_scan = None
        self.scan_combo.blockSignals(True)
        self.scan_combo.clear()
        if case:
            for s in self.ctx.scans.list_scans(case.id):
                state = "" if s["status"] == "completed" else f" ({s['status']})"
                self.scan_combo.addItem(
                    f"{_SCAN_TYPES.get(s['scan_type'], s['scan_type'])}{state} · {Path(s['source_path']).name} · "
                    f"{s['findings_count']} file(s) · {local_time(s['started_at'])}", s["id"])
        idx = self.scan_combo.findData(want)
        self.scan_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.scan_combo.blockSignals(False)
        self._update_empty_banner()
        self.load_findings()

    def _update_empty_banner(self) -> None:
        case = self.ctx.active_case
        has_scans = self.scan_combo.count() > 0
        self.split.setVisible(has_scans)
        self.scan_combo.setVisible(has_scans)
        if has_scans:
            self.empty_banner.setVisible(False)
            return
        if not case:
            text = ("<b>Nothing here yet.</b> Start on the <b>Home</b> page. To see files from an earlier session, click "
                    "<b>Continue last session</b> there, or choose the session under <b>More → Cases</b>.")
        else:
            text = ("<b>No memory card scans yet.</b> Files found on a memory card or USB drive appear here. Files copied "
                    "from a phone are already saved in these folders:")
            copies = self.ctx.exports.phone_copies(case.id)
            if copies:
                what = {"deleted": "Recovered deleted items", "previews": "Photo previews from caches",
                        "photo_search": "Deleted photos (with evidence)",
                        "personal_data": "Contacts, messages and call log"}
                lines = [f"{what.get(c['kind'], 'Copied phone folders')}: "
                         f"{c['files']} file(s) → {_folder_link(c['destination'])}" for c in copies[:5]]
                text += "<br>• " + "<br>• ".join(lines)
            else:
                text += "<br>• Nothing has been copied from a phone yet."
        self.empty_banner.set_text(text)
        self.empty_banner.setVisible(True)

    def _fill_filter(self, rows: list[dict]) -> None:
        """Offer only the statuses that occur in this scan."""
        want = self.filter_combo.currentData()
        counts: dict[tuple[str, str], int] = {}
        for r in rows:
            counts[status_of(r)] = counts.get(status_of(r), 0) + 1
        self.filter_combo.blockSignals(True)
        self.filter_combo.clear()
        self.filter_combo.addItem(f"All files ({len(rows)})", None)
        for (key, label), n in sorted(counts.items(), key=lambda kv: -kv[1]):
            self.filter_combo.addItem(f"{label} ({n})", key)
        self.filter_combo.setCurrentIndex(max(0, self.filter_combo.findData(want)))
        self.filter_combo.blockSignals(False)
        self.filter_combo.setVisible(len(counts) > 1)

    def load_findings(self) -> None:
        sid = self.scan_combo.currentData()
        all_rows = self.ctx.scans.findings(sid) if sid is not None else []
        self._fill_filter(all_rows)
        status = self.filter_combo.currentData()
        self.rows = [r for r in all_rows if status is None or status_of(r)[0] == status]
        table_rows = []
        for r in self.rows:
            chk = item("", data=r["id"])
            chk.setFlags(chk.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            chk.setCheckState(Qt.CheckState.Unchecked)
            key, label = status_of(r)
            style = _STATUS_STYLE.get(key) or key.split(":", 1)[-1]
            table_rows.append([
                chk, item(r["recovery_id"] or f"#{r['id']}"), item(r["original_name"] or r["filename"]),
                item(r["file_type"].upper()), item(human_size(r["file_size"]), align_right=True),
                item(_enum_label(RecoveryMethod, r["recovery_method"])),
                item(_enum_label(AllocationStatus, r["allocation_status"])), item(label, status=style),
                item(r["confidence"] or ""), item(r["failure_reason"] or r["validation_detail"]),
            ])
        fill_table(self.table, table_rows)
        by: dict[str, int] = {}
        for r in all_rows:
            label = status_of(r)[1]
            by[label] = by.get(label, 0) + 1
        dup = sum(1 for r in all_rows if r["duplicate_of"])
        self.summary.setText(f"{len(all_rows)} file(s) found: " + ", ".join(f"{k} {v}" for k, v in sorted(by.items()))
                             + (f" · {dup} exact duplicate(s)" if dup else ""))
        self.detail.setText("Click a file to see more about it.")
        self.preview_btn.setVisible(False)
        self.image.clear()
        idle = self.task is None
        self.export_btn.setEnabled(bool(self.rows) and idle)
        for b in self.select_btns:
            b.setEnabled(bool(self.rows))

    def _check_all(self, on: bool) -> None:
        for i in range(self.table.rowCount()):
            self.table.item(i, 0).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def select_validated(self) -> None:
        for i, r in enumerate(self.rows):
            key = status_of(r)[0]
            ok = key in ("recoverable", "legacy:validated") and not r["duplicate_of"] and bool(r["content_hash"])
            self.table.item(i, 0).setCheckState(Qt.CheckState.Checked if ok else Qt.CheckState.Unchecked)

    def _current(self) -> dict | None:
        i = self.table.currentRow()
        if not 0 <= i < self.table.rowCount():
            return None
        fid = self.table.item(i, 0).data(Qt.ItemDataRole.UserRole)
        return next((r for r in self.rows if r["id"] == fid), None)

    def _selection_changed(self) -> None:
        r = self._current()
        self.image.clear()
        if not r:
            return
        st = ValidationStatus(r["validation_status"])
        meta = json.loads(r["metadata_json"] or "{}") if r["metadata_json"] else {}
        times = meta.get("times") or {}
        offset = (f"{r['source_offset']:,} (0x{r['source_offset']:X})" if r["source_offset"] >= 0 else "none (no content)")
        technical = self.details_btn.isChecked()
        rows = [
            ("File name", r["original_name"] or r["filename"]),
            ("Recovery ID", r["recovery_id"] or f"#{r['id']}"),
            ("Original name", r["original_name"] or "not known (generated name used)"),
            ("Original path", r["original_path"] or ""),
            ("Name in metadata", meta.get("name_in_metadata", "")),
            ("Generated name", r["filename"]),
            ("Type", f"{r['file_type'].upper()} (.{r['extension']})"),
            ("Size", f"{r['file_size']:,} bytes"),
            ("Storage source", r["storage_source"] or ""),
            ("Byte offset", offset),
            ("Recovery method", _enum_label(RecoveryMethod, r["recovery_method"])),
            ("Allocation", _enum_label(AllocationStatus, r["allocation_status"])),
            ("Layout", f"{meta.get('layout', '')} {meta.get('layout_note', '')}".strip()),
            ("Validation", f"{st.label} – {r['validation_detail']}"),
            ("Recovery status", status_of(r)[1]),
            ("Confidence", r["confidence"] or "not rated (older scan)"),
            ("Complete / partial", r["completeness"] or ""),
            ("Problem", r["failure_reason"] or ""),
            ("Times", " · ".join(f"{k} {v}" for k, v in times.items())),
            ("SHA-256", r["content_hash"] or "none – no content was reconstructed"),
        ]
        self.detail.setText("".join(f"<b>{escape(k)}:</b> {escape(str(v))}<br>" for k, v in rows
                                    if v and (technical or k in _SIMPLE_FIELDS)))
        has_content = bool(r["content_hash"])
        self.preview_btn.setVisible(has_content and r["file_type"] in ("jpeg", "png"))

    def preview(self) -> None:
        r = self._current()
        if not r:
            return
        limit = self.ctx.config.max_decode_bytes

        def work(p, c):
            row, data = self.ctx.scans.read_finding_bytes(r["id"], limit)
            if data is None:
                return None
            return render_thumbnail(data)

        def done(png: bytes | None) -> None:
            if png is None:
                self.image.setText("Too large to preview safely.")
                return
            self.image.setPixmap(QPixmap.fromImage(QImage.fromData(png)))

        def failed(e: str) -> None:
            self.image.setText("This picture is damaged and cannot be shown.")
            self.image.setToolTip(e)

        self.image.setToolTip("")
        start_task(work, on_result=done, on_error=failed)

    # ---------------------------------------------------------------- export
    def export(self) -> None:
        case = self.ctx.require_case(self)
        if not case:
            return
        ids = [self.table.item(i, 0).data(Qt.ItemDataRole.UserRole) for i in range(self.table.rowCount())
               if self.table.item(i, 0).checkState() == Qt.CheckState.Checked]
        if not ids:
            QMessageBox.information(self, "Export", "Tick the files you want to save.")
            return
        d = QFileDialog.getExistingDirectory(self, "Where should the files be saved? Choose a different drive than the card image")
        if not d:
            return
        dest = Path(d)
        try:
            self.ctx.exports.check_destination(dest, self.ctx.exports.source_paths_for(ids))
        except RecoverXError as exc:
            QMessageBox.warning(self, "Destination refused", str(exc))
            return
        self.progress.setVisible(True)
        self.progress.setRange(0, len(ids))

        def on_progress(p) -> None:
            i, n, name = p
            self.progress.setValue(i)
            self.summary.setText(f"Saving {name} ({i + 1}/{n})")

        def done(s: ExportSummary) -> None:
            msg = f"Saved {s.exported} file(s) to:\n{s.destination}"
            if s.cancelled:
                msg = "Cancelled.\n" + msg
            if s.failed:
                msg += "\n\nFailed:\n" + "\n".join(s.failed[:20])
            QMessageBox.information(self, "Export", msg)
            self.ctx.data_changed.emit()

        def finished() -> None:
            self.task = None
            self.progress.setVisible(False)
            self.export_btn.setEnabled(True)
            self.cancel_btn.setVisible(False)

        keep_folders = self.folders_chk.isChecked()
        self.export_btn.setEnabled(False)
        self.cancel_btn.setVisible(True)
        self.task = start_task(
            lambda p, c: self.ctx.exports.export_findings(case.id, ids, dest, original_folders=keep_folders,
                                                          progress=lambda *a: p(a), cancel=c),
            on_result=done, on_progress=on_progress, on_error=lambda e: QMessageBox.warning(self, "Export failed", e),
            on_done=finished)
