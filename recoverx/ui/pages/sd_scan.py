"""Memory card / USB: register a disk image, then Device Analysis, Quick Scan (deleted filesystem records) and
Deep Scan (carving of unallocated space) with the core recovery engine. Technical options are hidden until asked for."""

from __future__ import annotations

import json
import time
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QMessageBox, QProgressBar, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from recoverx.analysis.feasibility import FeasibilityLabel
from recoverx.engines.carving.carver import CarveProgress
from recoverx.engines.carving.types import FileType
from recoverx.engines.recovery.model import AllocationStatus, RecoveryMethod, RecoveryStatus
from recoverx.services.recovery_service import RecoveryScanSummary
from recoverx.services.scan_service import RegisterProgress, SourceRecord
from recoverx.ui.context import AppContext
from recoverx.ui.theme import FEASIBILITY_COLORS
from recoverx.ui.widgets import Card, DetailsToggle, Page, emphasize, human_size, item, make_table, muted, RichText, StatusLabel
from recoverx.ui.workers import Task, start_task

_LIVE_ROWS = 300
_STATUS_STYLE = {"recoverable": "validated", "partially_recoverable": "partially_valid", "metadata_found": "incomplete",
                 "unrecoverable": "corrupted", "not_supported": "not_validated", "backup_available": "validated"}


_TECHNICAL_COLUMNS = (0, 4, 5, 7)  # recovery ID, method, allocation, confidence
_CHANCES = {FeasibilityLabel.FAVORABLE: "favorable", FeasibilityLabel.POSSIBLE_WITH_LIMITATIONS: "possible, with limits",
            FeasibilityLabel.LOW: "low", FeasibilityLabel.NOT_ACCESSIBLE: "this file cannot be read",
            FeasibilityLabel.INSUFFICIENT_EVIDENCE: "unknown"}
IMAGE_HELP = (
    "RecoverX reads an <b>image</b>: a complete copy of the card in one file. The card itself stays untouched.<ol>"
    "<li>Stop using the card, so nothing gets overwritten.</li>"
    "<li>Put it in a card reader. If Windows offers to format it, choose <b>Cancel</b>.</li>"
    "<li>Use an imaging program, for example <b>FTK Imager</b>: File → Create Disk Image → Physical Drive → choose the "
    "card → type <b>Raw (dd)</b>.</li>"
    "<li>Save the image on this computer or another drive, never on the card.</li>"
    "<li>Come back and click <b>Choose image file</b>.</li></ol>")


class SdScanPage(Page):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__(
            "Memory card or USB drive",
            "Find deleted files. RecoverX reads a copy (image) of the card and never changes it.",
        )
        self.ctx = ctx
        self.task: Task | None = None
        self.last_scan_id: int | None = None
        self._t0 = 0.0
        self._done0: int | None = None

        src_card = Card("1 · Choose the image of your card")
        sb = QHBoxLayout()
        self.source_combo = QComboBox()
        self.source_combo.currentIndexChanged.connect(self._show_source)
        self.add_btn = QPushButton("Choose image file…")
        self.add_btn.clicked.connect(self.add_image)
        self.image_help_btn = QPushButton("How do I make an image?")
        self.image_help_btn.setObjectName("Link")
        self.image_help_btn.clicked.connect(self.show_image_help)
        sb.addWidget(self.source_combo, 1)
        sb.addWidget(self.add_btn)
        sb.addWidget(self.image_help_btn)
        sb.addStretch(0)
        src_card.layout_.addLayout(sb)
        self.src_short = StatusLabel()
        src_card.layout_.addWidget(self.src_short)
        # scrolls instead of making the window taller when the advanced options are open
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        inner.setObjectName("Page")
        page = QVBoxLayout(inner)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(12)
        scroll.setWidget(inner)
        self.body.addWidget(scroll, 1)
        page.addWidget(src_card)

        scan_card = Card("2 · Search for deleted files")
        scan_card.layout_.addWidget(muted(
            "Start with Quick scan: it is fast and finds files with their names. Something missing? Deep scan takes "
            "longer and searches all the free space."))
        bb = QHBoxLayout()
        self.quick_btn = QPushButton("Quick scan")
        self.quick_btn.setObjectName("Primary")
        self.quick_btn.setToolTip("Deleted files from the filesystem's own records: original names, folders, dates.")
        self.quick_btn.clicked.connect(lambda: self.start_scan("quick"))
        self.scan_btn = QPushButton("Deep scan")
        self.scan_btn.setToolTip("Searches the free (unallocated) space byte by byte for photos, videos, documents, "
                                 "audio and archives.")
        self.scan_btn.clicked.connect(lambda: self.start_scan("deep"))
        self.resume_btn = QPushButton("Continue last scan")
        self.resume_btn.setToolTip("Continues the last Deep scan of this image where it stopped. Its results are kept.")
        self.resume_btn.clicked.connect(self.resume_scan)
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.clicked.connect(self.toggle_pause)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(lambda: self.task and self.task.cancel())
        self.results_btn = QPushButton("Show found files →")
        self.results_btn.setObjectName("Primary")
        self.results_btn.clicked.connect(lambda: self.ctx.navigate.emit("results", self.last_scan_id))
        for b in (self.quick_btn, self.scan_btn, self.resume_btn, self.pause_btn, self.cancel_btn):
            bb.addWidget(b)
        bb.addStretch(1)
        bb.addWidget(self.results_btn)
        scan_card.layout_.addLayout(bb)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        scan_card.layout_.addWidget(self.progress)
        self.op_lbl = StatusLabel()
        scan_card.layout_.addWidget(self.op_lbl)
        self.counts_lbl = StatusLabel()
        self.counts_lbl.setObjectName("Muted")
        scan_card.layout_.addWidget(self.counts_lbl)

        self.advanced = self._advanced_panel()
        self.advanced_btn = DetailsToggle(self.advanced, label="advanced options")
        scan_card.layout_.addWidget(self.advanced_btn)
        scan_card.layout_.addWidget(self.advanced)
        page.addWidget(scan_card)

        self.live_card = Card("Found so far")
        self.live = make_table(["Recovery ID", "Name", "Type", "Size", "Method", "Allocation", "Status", "Confidence"],
                               stretch_last=False)
        for col in (1, 4, 5):
            self.live.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        self.live.setColumnWidth(6, 180)
        self.live_card.layout_.addWidget(self.live)
        self.live.setMinimumHeight(150)
        page.addWidget(self.live_card, 1)
        page.addStretch(0)
        self.advanced_btn.toggled.connect(self._show_technical_columns)
        self._show_technical_columns(False)
        self._counts: dict[str, int] = {}
        self._update_buttons()

    def _advanced_panel(self) -> QWidget:
        """Technical facts about the image, file types, unmapped space and the image check."""
        panel = QWidget()
        cols = QHBoxLayout(panel)
        cols.setContentsMargins(0, 0, 0, 0)
        cols.setSpacing(16)
        self.src_info = RichText("", max_height=330)
        self.src_info.setMinimumHeight(200)
        cols.addWidget(self.src_info, 1)
        right = QVBoxLayout()
        right.addWidget(muted("File types for Deep scan:"))
        self.type_boxes: dict[FileType, QCheckBox] = {}
        tb = QHBoxLayout()
        short = {"jpeg": "JPEG", "png": "PNG", "pdf": "PDF", "zip": "ZIP / Office", "mp4": "MP4 / MOV", "wav": "WAV"}
        for ft in FileType:
            cb = QCheckBox(short.get(ft.value, ft.label))
            cb.setToolTip(ft.label)
            cb.setChecked(True)
            self.type_boxes[ft] = cb
            tb.addWidget(cb)
        tb.addStretch(1)
        right.addLayout(tb)
        self.unmapped_box = QCheckBox("Also search space without an allocation map")
        self.unmapped_box.setToolTip(
            "Deep scan normally reads only the free space of a supported filesystem (FAT, exFAT, ext4). Tick this to "
            "also carve unsupported filesystems and space outside partitions; results there are labelled 'no "
            "allocation map' because they may be files that still exist.")
        right.addWidget(self.unmapped_box)
        self.analysis_btn = QPushButton("Check image")
        self.analysis_btn.setToolTip("Which filesystems are in the image, and which methods work on it.")
        self.analysis_btn.clicked.connect(self.device_analysis)
        ab = QHBoxLayout()
        ab.addWidget(self.analysis_btn)
        ab.addStretch(1)
        right.addLayout(ab)
        self.analysis_lbl = RichText("", max_height=170)
        self.analysis_lbl.setMinimumHeight(170)
        self.analysis_lbl.setVisible(False)
        right.addWidget(self.analysis_lbl)
        right.addStretch(1)
        cols.addLayout(right, 1)
        return panel

    def _show_technical_columns(self, on: bool) -> None:
        for col in _TECHNICAL_COLUMNS:
            self.live.setColumnHidden(col, not on)

    def show_image_help(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("How to make an image")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(IMAGE_HELP)
        box.open()

    # ----------------------------------------------------------------- state
    def _update_buttons(self) -> None:
        busy = self.task is not None
        has_src = self.source_combo.currentData() is not None
        self.add_btn.setEnabled(not busy)
        self.source_combo.setEnabled(not busy)
        self.scan_btn.setEnabled(not busy and has_src)
        self.quick_btn.setEnabled(not busy and has_src)
        self.analysis_btn.setEnabled(not busy and has_src)
        self.source_combo.setVisible(has_src)
        self.add_btn.setText("Choose another image…" if has_src else "Choose image file…")
        emphasize(self.add_btn, not has_src)
        emphasize(self.quick_btn, self.last_scan_id is None)
        for w in (self.cancel_btn, self.pause_btn, self.progress):
            w.setVisible(busy)
        self.live_card.setVisible(self.live.rowCount() > 0)
        self.pause_btn.setText("Resume" if busy and self.task.cancel_token.is_paused else "Pause")
        self.resume_btn.setVisible(not busy and self._resumable_scan() is not None)
        self.results_btn.setVisible(not busy and self.last_scan_id is not None)

    def _resumable_scan(self) -> dict | None:
        case, sid = self.ctx.active_case, self.source_combo.currentData()
        return self.ctx.recovery.resumable_scan(case.id, sid) if case and sid is not None else None

    def toggle_pause(self) -> None:
        if self.task is None:
            return
        token = self.task.cancel_token
        if token.is_paused:
            token.resume()
        else:
            token.pause()
            self.op_lbl.setText("Paused. The scan goes on when you press Resume.")
        self._update_buttons()

    def refresh(self) -> None:
        if self.task is not None:
            return
        current = self.source_combo.currentData()
        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        case = self.ctx.active_case
        rows = [s for s in self.ctx.scans.list_sources(case.id) if s["source_type"] == "disk_image"] if case else []
        for s in rows:
            self.source_combo.addItem(f"{Path(s['source_path']).name}  ({human_size(s['source_size'])})", s["id"])
            self.source_combo.setItemData(self.source_combo.count() - 1, s["source_path"], Qt.ItemDataRole.ToolTipRole)
        self._sources = {s["id"]: s for s in rows}
        idx = self.source_combo.findData(current)
        self.source_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.source_combo.blockSignals(False)
        self._show_source()
        self._update_buttons()

    def _show_source(self) -> None:
        sid = self.source_combo.currentData()
        s = getattr(self, "_sources", {}).get(sid)
        if not s:
            self.src_info.setText("No image chosen yet.")
            self.src_short.setText("")
            self._update_buttons()
            return
        meta = json.loads(s["metadata_json"] or "{}")
        parts = meta.get("partitions", [])
        part_txt = "<br>".join(
            f"&nbsp;&nbsp;#{p['index']} {p['type_name']} at {p['start_offset']:,} · {human_size(p['size_bytes'])} · "
            f"FS: {p['filesystem'] or 'unrecognised'}" for p in parts) or "&nbsp;&nbsp;none identified"
        notes = "".join(f"<br>&nbsp;&nbsp;⚠ {n}" for n in meta.get("partition_notes", []))
        warn = f"<br><span style='color:#e05d5d'>⚠ {meta['container_warning']}</span>" if meta.get("container_warning") else ""
        self.src_info.setText(
            f"<b>Path:</b> {s['source_path']}<br><b>Size:</b> {s['source_size']:,} bytes ({human_size(s['source_size'])})"
            f"<br><b>SHA-256:</b> <span style='font-family:Consolas'>{s['source_hash']}</span>"
            f"<br><b>Partition scheme:</b> {s['partition_scheme']}<br>{part_txt}{notes}{warn}"
            + self._feasibility_html(meta))
        label, color = self._feasibility(meta)
        self.src_short.setText(f"Chances: <span style='color:{color};font-weight:600'>{_CHANCES[label]}</span>{warn}")
        self._update_buttons()

    @staticmethod
    def _feasibility(meta: dict) -> tuple[FeasibilityLabel, str]:
        label = meta.get("feasibility", {}).get("label", "insufficient_evidence")
        return FeasibilityLabel(label), FEASIBILITY_COLORS.get(label, "#8b96a8")

    def _feasibility_html(self, meta: dict) -> str:
        f = meta.get("feasibility", {})
        label, color = self._feasibility(meta)
        reasons = "".join(f"<li>{r}</li>" for r in f.get("reasons", []))
        factors = " · ".join(f"{k}: {v}" for k, v in f.get("factors", {}).items())
        return (
            f"<br><b>Feasibility:</b> <span style='color:{color};font-weight:600'>{label.label}</span>"
            f"<ul style='margin-left:-20px'>{reasons}</ul><span style='color:#8b96a8'>{factors}</span>")

    # --------------------------------------------------------------- actions
    def add_image(self) -> None:
        case = self.ctx.require_case(self)
        if not case:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Select disk image", "",
                                              "Disk images (*.img *.dd *.raw *.bin *.iso);;All files (*)")
        if not path:
            return

        def on_progress(p: RegisterProgress) -> None:
            self.op_lbl.setText(f"Reading the image: {human_size(p.done)} of {human_size(p.total)}")
            self.progress.setValue(int(1000 * p.done / p.total) if p.total else 0)

        def done(rec: SourceRecord) -> None:
            self.op_lbl.setText("The image is ready. Start with Quick scan.")
            self.ctx.data_changed.emit()
            self.task = None
            self.refresh()
            idx = self.source_combo.findData(rec.id)
            if idx >= 0:
                self.source_combo.setCurrentIndex(idx)

        self.task = start_task(
            lambda p, c: self.ctx.scans.register_image_source(case.id, path, progress=p, cancel=c),
            on_result=done, on_progress=on_progress, on_error=lambda e: QMessageBox.warning(self, "Source", e),
            on_cancelled=lambda: self.op_lbl.setText("Cancelled."), on_done=self._finished)
        self._update_buttons()

    def device_analysis(self) -> None:
        case = self.ctx.require_case(self)
        sid = self.source_combo.currentData()
        if not case or sid is None:
            return

        def done(rep) -> None:
            caps = "".join(
                f"<li><span style='color:{'#3fb27f' if c.available else '#e05d5d'};font-weight:600'>"
                f"{'Available' if c.available else 'Not available'}</span> – {escape(c.method)}: "
                f"<span style='color:#8b96a8'>{escape(c.detail)}</span></li>" for c in rep.capabilities)
            vols = "".join(
                f"<li>{escape(str(v.get('label')))}: {escape(str(v.get('filesystem')))}"
                + (f" – {escape(str(v['not_parsed']))}" if v.get("not_parsed") else
                   f", {v.get('free_clusters', v.get('free_blocks', '?'))} free unit(s) of {human_size(int(v.get('unit_size', 0)))}")
                + "</li>" for v in rep.volumes)
            alloc = " · ".join(f"{k}: {human_size(v)}" for k, v in rep.allocation.items() if v)
            notes = "".join(f"<li>{escape(n)}</li>" for n in rep.notes)
            self.analysis_lbl.setText(f"<b>Image check</b><ul>{vols}</ul>Space: {alloc}<ul>{caps}</ul>"
                                      + (f"<ul>{notes}</ul>" if notes else ""))
            self.analysis_lbl.setVisible(True)
            self.op_lbl.setText("Image check finished.")
            if not any(c.available for c in rep.capabilities[:1]):
                self.unmapped_box.setChecked(True)  # nothing parsed: only whole-image carving can help
            self.ctx.data_changed.emit()

        self.task = start_task(lambda p, c: self.ctx.recovery.device_analysis(case.id, sid), on_result=done,
                               on_error=lambda e: QMessageBox.warning(self, "Image check", e),
                               on_done=self._finished)
        self.op_lbl.setText("Analysing the image (read-only)…")
        self._update_buttons()

    def start_scan(self, mode: str = "deep") -> None:
        case = self.ctx.require_case(self)
        sid = self.source_combo.currentData()
        types = tuple(ft for ft, cb in self.type_boxes.items() if cb.isChecked())
        if not case or sid is None:
            return
        if mode == "deep" and not types:
            QMessageBox.information(self, "Scan", "Select at least one file type.")
            return
        unmapped = self.unmapped_box.isChecked()

        def work(progress, cancel):
            def found(c: dict) -> None:
                progress(("finding", c))
            if mode == "quick":
                return self.ctx.recovery.quick_scan(case.id, sid, progress=lambda m: progress(("op", m)),
                                                    on_candidate=found, cancel=cancel)
            return self.ctx.recovery.deep_scan(case.id, sid, types, include_unmapped=unmapped, progress=progress,
                                               on_candidate=found, cancel=cancel)

        self._start(work)

    def resume_scan(self) -> None:
        case = self.ctx.require_case(self)
        scan = self._resumable_scan()
        if not case or scan is None:
            return

        def work(progress, cancel):
            return self.ctx.recovery.resume_scan(case.id, scan["id"], progress=progress,
                                                 on_candidate=lambda c: progress(("finding", c)), cancel=cancel)

        self._start(work)

    def _start(self, work) -> None:
        self.live.setRowCount(0)
        self._counts = {}
        self.counts_lbl.setText("")
        self._t0, self._done0 = time.monotonic(), None
        self.task = start_task(work, on_progress=self._on_progress, on_result=self._on_done,
                               on_error=lambda e: QMessageBox.warning(self, "Scan failed", e),
                               on_cancelled=lambda: self.op_lbl.setText("Cancelled."), on_done=self._finished)
        self.op_lbl.setText("Starting…")
        self._update_buttons()

    def _on_progress(self, p) -> None:
        if isinstance(p, tuple) and p[0] == "op":
            self.op_lbl.setText(p[1])
            return
        if isinstance(p, tuple) and p[0] == "finding":
            f = p[1]
            st = RecoveryStatus(f["recovery_status"])
            self._counts[st.label] = self._counts.get(st.label, 0) + 1
            self.live.insertRow(0)
            cells = [item(f["recovery_id"]), item(f["original_name"] or f["generated_name"]),
                     item(f["file_type"].upper()), item(human_size(f["estimated_size"]), align_right=True),
                     item(RecoveryMethod(f["recovery_method"]).label),
                     item(AllocationStatus(f["allocation_status"]).label),
                     item(st.label, status=_STATUS_STYLE.get(st.value)), item(f["confidence"])]
            for col, cell in enumerate(cells):
                self.live.setItem(0, col, cell)
            self.live_card.setVisible(True)
            if self.live.rowCount() > _LIVE_ROWS:
                self.live.setRowCount(_LIVE_ROWS)
            self.counts_lbl.setText("  ·  ".join(f"{k}: {v}" for k, v in sorted(self._counts.items())))
            return
        if isinstance(p, CarveProgress) and not p.bytes_total:
            self.op_lbl.setText(p.operation)
            return
        if isinstance(p, CarveProgress):
            if self._done0 is None:  # a continued scan does not start at zero
                self._t0, self._done0 = time.monotonic(), p.bytes_done
            self.progress.setValue(int(1000 * p.bytes_done / p.bytes_total))
            elapsed = time.monotonic() - self._t0
            rate = (p.bytes_done - self._done0) / elapsed if elapsed > 1 else 0
            eta = f" · ~{(p.bytes_total - p.bytes_done) / rate:.0f}s left" if rate and p.bytes_done > p.bytes_total * 0.02 else ""
            if self.task is not None and self.task.cancel_token.is_paused:
                return  # a message that was still on its way
            self.op_lbl.setText(f"Searching: {human_size(p.bytes_done)} of {human_size(p.bytes_total)} · "
                                f"{p.candidates} file(s) found{eta}")
            self.op_lbl.setToolTip(f"{p.operation} · offset 0x{p.current_offset:X}")

    def _on_done(self, s: RecoveryScanSummary) -> None:
        self.last_scan_id = s.scan_id
        if s.status == "completed":
            self.progress.setValue(1000)
        quick, st = s.mode == "quick_scan", s.stats
        title = "Quick scan" if quick else "Deep scan"
        msg = f"<b>{title} {'finished' if s.status == 'completed' else escape(s.status)}: {s.candidates} file(s) found.</b>"
        if quick:
            facts = (f"{st.get('live_files', 0)} existing file(s) skipped, {st.get('deleted_records', 0)} deleted "
                     f"record(s), {st.get('deleted_folders', 0)} deleted folder(s)")
            if not s.candidates:
                msg += " Try Deep scan next."
        else:
            free = (st.get("allocation_totals") or {}).get("unallocated", 0)
            facts = (f"searched {human_size(int(st.get('bytes_scanned', 0)))} ({human_size(int(free))} free space); "
                     f"{st.get('rejected_signatures', 0)} false signature(s) rejected")
            if not s.candidates and not free and not self.unmapped_box.isChecked():
                msg += (" RecoverX cannot tell which space on this card is free. Open the advanced options and tick "
                        "“Also search space without an allocation map”.")
        notes = " ".join(escape(str(n)) for n in (st.get("notes") or [])[:3])
        if notes:
            msg += f"<br><span style='color:#8b96a8'>{notes}</span>"
        self.op_lbl.setToolTip(f"Scan #{s.scan_id}: {facts}")
        if s.error:
            msg += f"<br>Error: {escape(s.error)}"
            QMessageBox.warning(self, "Scan", s.error)
        self.op_lbl.setText(msg)
        self.ctx.data_changed.emit()

    def _finished(self) -> None:
        self.task = None
        self._update_buttons()
