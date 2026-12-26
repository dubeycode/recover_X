"""SD Card Recovery: register a disk image, then Device Analysis, Quick Scan (deleted filesystem records) and
Deep Scan (carving of unallocated space) with the core recovery engine."""

from __future__ import annotations

import json
import time
from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QProgressBar, QPushButton,
)

from recoverx.analysis.feasibility import FeasibilityLabel
from recoverx.engines.carving.carver import CarveProgress
from recoverx.engines.carving.types import FileType
from recoverx.engines.recovery.model import AllocationStatus, RecoveryMethod, RecoveryStatus
from recoverx.services.recovery_service import RecoveryScanSummary
from recoverx.services.scan_service import RegisterProgress, SourceRecord
from recoverx.ui.context import AppContext
from recoverx.ui.theme import FEASIBILITY_COLORS
from recoverx.ui.widgets import Banner, Card, Page, human_size, item, make_table, muted, RichText
from recoverx.ui.workers import Task, start_task

_LIVE_ROWS = 300
_STATUS_STYLE = {"recoverable": "validated", "partially_recoverable": "partially_valid", "metadata_found": "incomplete",
                 "unrecoverable": "corrupted", "not_supported": "not_validated", "backup_available": "validated"}


class SdScanPage(Page):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__(
            "SD Card Recovery",
            "Analyze a raw disk image (.img/.dd/.bin) of an SD card or USB drive. The image is opened read-only.",
        )
        self.ctx = ctx
        self.task: Task | None = None
        self.last_scan_id: int | None = None
        self._t0 = 0.0
        self._done0: int | None = None

        self.body.addWidget(Banner(
            "<b>Preserve the original card.</b> Create an image with a dedicated imaging tool and stop using the card. "
            "<b>Quick Scan</b> reads the card's filesystem for deleted files (names, folders, dates). <b>Deep Scan</b> "
            "searches only the card's free space, so files that still exist are never reported as recovered. "
            "Fragmented files cannot be reassembled; every result is validated. No recovery percentage is estimated."))

        row = QHBoxLayout()
        src_card = Card("1 · Source")
        sb = QHBoxLayout()
        self.source_combo = QComboBox()
        self.source_combo.currentIndexChanged.connect(self._show_source)
        self.add_btn = QPushButton("Add disk image…")
        self.add_btn.setObjectName("Primary")
        self.add_btn.clicked.connect(self.add_image)
        sb.addWidget(self.source_combo, 1)
        sb.addWidget(self.add_btn)
        src_card.layout_.addLayout(sb)
        self.src_info = QLabel("No source registered for the active case.")
        self.src_info.setWordWrap(True)
        self.src_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        src_card.layout_.addWidget(self.src_info)
        self.feas = QLabel()
        self.feas.setWordWrap(True)
        src_card.layout_.addWidget(self.feas)
        src_card.layout_.addStretch(1)
        row.addWidget(src_card, 3)

        scan_card = Card("2 · Analyze and scan")
        scan_card.layout_.addWidget(muted("File types for Deep Scan:"))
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
        scan_card.layout_.addLayout(tb)
        self.unmapped_box = QCheckBox("Also search space without an allocation map")
        self.unmapped_box.setToolTip(
            "Deep Scan normally reads only the free space of a supported filesystem (FAT, exFAT, ext4). Tick this to "
            "also carve unsupported filesystems and space outside partitions; results there are labelled 'no "
            "allocation map' because they may be files that still exist.")
        self.unmapped_box.setChecked(False)
        scan_card.layout_.addWidget(self.unmapped_box)
        bb = QHBoxLayout()
        self.analysis_btn = QPushButton("Device analysis")
        self.analysis_btn.clicked.connect(self.device_analysis)
        self.quick_btn = QPushButton("Quick Scan")
        self.quick_btn.setToolTip("Deleted files from the filesystem's own records: original names, folders, dates.")
        self.quick_btn.clicked.connect(lambda: self.start_scan("quick"))
        self.scan_btn = QPushButton("Deep Scan")
        self.scan_btn.setObjectName("Primary")
        self.scan_btn.setToolTip("Searches the free (unallocated) space byte by byte for photos, videos, documents, "
                                 "audio and archives.")
        self.scan_btn.clicked.connect(lambda: self.start_scan("deep"))
        self.resume_btn = QPushButton("Continue scan")
        self.resume_btn.setToolTip("Continues the last Deep Scan of this source where it stopped. Its results are kept.")
        self.resume_btn.clicked.connect(self.resume_scan)
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.clicked.connect(self.toggle_pause)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(lambda: self.task and self.task.cancel())
        self.results_btn = QPushButton("View results →")
        self.results_btn.clicked.connect(lambda: self.ctx.navigate.emit("results", self.last_scan_id))
        bb.addWidget(self.analysis_btn)
        bb.addWidget(self.quick_btn)
        bb.addWidget(self.scan_btn)
        bb.addWidget(self.resume_btn)
        bb.addWidget(self.pause_btn)
        bb.addWidget(self.cancel_btn)
        bb.addWidget(self.results_btn)
        bb.addStretch(1)
        scan_card.layout_.addLayout(bb)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        scan_card.layout_.addWidget(self.progress)
        self.op_lbl = muted("Idle")
        scan_card.layout_.addWidget(self.op_lbl)
        self.counts_lbl = QLabel("")
        self.counts_lbl.setWordWrap(True)
        scan_card.layout_.addWidget(self.counts_lbl)
        self.analysis_lbl = RichText("", max_height=190)
        scan_card.layout_.addWidget(self.analysis_lbl)
        scan_card.layout_.addStretch(1)
        row.addWidget(scan_card, 2)
        self.body.addLayout(row)

        live = Card("Live findings (most recent)")
        self.live = make_table(["Recovery ID", "Name", "Type", "Size", "Method", "Allocation", "Status", "Confidence"],
                               stretch_last=False)
        for col in (1, 4, 5):
            self.live.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        live.layout_.addWidget(self.live)
        self.body.addWidget(live, 1)
        self._counts: dict[str, int] = {}
        self._update_buttons()

    # ----------------------------------------------------------------- state
    def _update_buttons(self) -> None:
        busy = self.task is not None
        has_src = self.source_combo.currentData() is not None
        self.add_btn.setEnabled(not busy)
        self.source_combo.setEnabled(not busy)
        self.scan_btn.setEnabled(not busy and has_src)
        self.quick_btn.setEnabled(not busy and has_src)
        self.analysis_btn.setEnabled(not busy and has_src)
        self.cancel_btn.setEnabled(busy)
        self.pause_btn.setEnabled(busy)
        self.pause_btn.setText("Resume" if busy and self.task.cancel_token.is_paused else "Pause")
        self.resume_btn.setVisible(not busy and self._resumable_scan() is not None)
        self.results_btn.setEnabled(not busy and self.last_scan_id is not None)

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
            self.source_combo.addItem(f"#{s['id']}  {s['source_path']}  ({human_size(s['source_size'])})", s["id"])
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
            self.src_info.setText("No source registered for the active case." if self.ctx.active_case else
                                  "Select or create a case first.")
            self.feas.setText("")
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
            f"<br><b>Partition scheme:</b> {s['partition_scheme']}<br>{part_txt}{notes}{warn}")
        f = meta.get("feasibility", {})
        label = f.get("label", "insufficient_evidence")
        color = FEASIBILITY_COLORS.get(label, "#8b96a8")
        reasons = "".join(f"<li>{r}</li>" for r in f.get("reasons", []))
        factors = " · ".join(f"{k}: {v}" for k, v in f.get("factors", {}).items())
        self.feas.setText(
            f"<b>Feasibility:</b> <span style='color:{color};font-weight:600'>{FeasibilityLabel(label).label}</span>"
            f"<ul style='margin-left:-20px'>{reasons}</ul><span style='color:#8b96a8'>{factors}</span>")
        self._update_buttons()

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
            self.op_lbl.setText(f"{p.stage} - {human_size(p.done)} of {human_size(p.total)}")
            self.progress.setValue(int(1000 * p.done / p.total) if p.total else 0)

        def done(rec: SourceRecord) -> None:
            self.op_lbl.setText("Source registered.")
            self.ctx.data_changed.emit()
            self.task = None
            self.refresh()
            idx = self.source_combo.findData(rec.id)
            if idx >= 0:
                self.source_combo.setCurrentIndex(idx)

        self.task = start_task(
            lambda p, c: self.ctx.scans.register_image_source(case.id, path, progress=p, cancel=c),
            on_result=done, on_progress=on_progress, on_error=lambda e: QMessageBox.warning(self, "Source", e),
            on_cancelled=lambda: self.op_lbl.setText("Registration cancelled."), on_done=self._finished)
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
            self.analysis_lbl.setText(f"<b>Device analysis</b><ul>{vols}</ul>Space: {alloc}<ul>{caps}</ul>"
                                      + (f"<ul>{notes}</ul>" if notes else ""))
            if not any(c.available for c in rep.capabilities[:1]):
                self.unmapped_box.setChecked(True)  # nothing parsed: only whole-image carving can help
            self.ctx.data_changed.emit()

        self.task = start_task(lambda p, c: self.ctx.recovery.device_analysis(case.id, sid), on_result=done,
                               on_error=lambda e: QMessageBox.warning(self, "Device analysis", e),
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
            eta = f" · ~{(p.bytes_total - p.bytes_done) / rate:.0f}s remaining at current rate" if rate and p.bytes_done > p.bytes_total * 0.02 else ""
            if self.task is not None and self.task.cancel_token.is_paused:
                return  # a message that was still on its way
            self.op_lbl.setText(f"{p.operation} · offset 0x{p.current_offset:X} · {human_size(p.bytes_done)} / "
                                f"{human_size(p.bytes_total)} · {p.candidates} candidate(s){eta}")

    def _on_done(self, s: RecoveryScanSummary) -> None:
        self.last_scan_id = s.scan_id
        if s.status == "completed":
            self.progress.setValue(1000)
        title = "Quick Scan" if s.mode == "quick_scan" else "Deep Scan"
        msg = f"{title} #{s.scan_id} {s.status}: {s.candidates} result(s)"
        st = s.stats
        if s.mode == "quick_scan":
            msg += (f"; {st.get('live_files', 0)} existing file(s) skipped, {st.get('deleted_records', 0)} deleted "
                    f"record(s), {st.get('deleted_folders', 0)} deleted folder(s).")
        else:
            free = (st.get("allocation_totals") or {}).get("unallocated", 0)
            msg += (f"; searched {human_size(int(st.get('bytes_scanned', 0)))} ({human_size(int(free))} free space); "
                    f"{st.get('rejected_signatures', 0)} false signature(s) rejected.")
        notes = st.get("notes") or []
        if notes:
            msg += " " + " ".join(str(n) for n in notes[:3])
        if s.error:
            msg += f" Error: {s.error}"
            QMessageBox.warning(self, "Scan", s.error)
        self.op_lbl.setText(msg)
        self.ctx.data_changed.emit()

    def _finished(self) -> None:
        self.task = None
        self._update_buttons()
