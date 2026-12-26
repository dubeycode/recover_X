"""Settings: operator, ADB path and engine safety limits."""

from __future__ import annotations

import os

from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFormLayout, QHBoxLayout, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSpinBox,
    QVBoxLayout, QWidget,
)

from recoverx.core.config import MiB
from recoverx.ui.context import AppContext
from recoverx.ui.widgets import Card, DetailsToggle, Page, muted


def _mib_spin(lo: int, hi: int) -> QSpinBox:
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setSuffix(" MiB")
    return s


class SettingsPage(Page):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__("Settings", "Most people never need to change anything here.")
        self.ctx = ctx
        card = Card()
        form = QFormLayout()
        self.operator = QLineEdit()
        self.adb = QLineEdit()
        self.adb.setPlaceholderText("Empty: found automatically, or set up on the Phone page")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_adb)
        adb_row = QHBoxLayout()
        adb_row.addWidget(self.adb, 1)
        adb_row.addWidget(browse)
        self.chunk = _mib_spin(1, 256)
        self.jpeg = _mib_spin(1, 2048)
        self.png = _mib_spin(1, 2048)
        self.pdf = _mib_spin(1, 4096)
        self.zip = _mib_spin(1, 8192)
        self.mp4 = _mib_spin(1, 65536)
        self.wav = _mib_spin(1, 8192)
        self.lookahead = _mib_spin(0, 512)
        self.decode = _mib_spin(1, 1024)
        self.same_volume = QCheckBox("Allow exporting to the same drive as the source image file")
        form.addRow("Operator name", self.operator)
        form.addRow("adb.exe path", adb_row)
        form.addRow("", self.same_volume)
        card.layout_.addLayout(form)
        card.layout_.addWidget(muted(
            "Same-drive export is off by default so recovered files are never written next to the evidence. "
            "Export into the image's own folder is always refused."))
        limits_box = QWidget()
        limits = QFormLayout(limits_box)
        limits.setContentsMargins(0, 0, 0, 0)
        limits.addRow(muted("Size limits protect against damaged or hostile data. Changes apply to new scans."))
        limits.addRow("Scan chunk size", self.chunk)
        limits.addRow("Max JPEG candidate size", self.jpeg)
        limits.addRow("Max PNG candidate size", self.png)
        limits.addRow("Max PDF candidate size", self.pdf)
        limits.addRow("Max ZIP / Office candidate size", self.zip)
        limits.addRow("Max MP4 / MOV candidate size", self.mp4)
        limits.addRow("Max WAV candidate size", self.wav)
        limits.addRow("PDF incremental-update look-ahead", self.lookahead)
        limits.addRow("Max bytes decoded for validation/preview", self.decode)
        card.layout_.addWidget(DetailsToggle(limits_box, label="size limits"))
        card.layout_.addWidget(limits_box)
        btns = QHBoxLayout()
        save = QPushButton("Save settings")
        save.setObjectName("Primary")
        save.clicked.connect(self.save)
        open_dir = QPushButton("Open data folder")
        open_dir.clicked.connect(lambda: os.startfile(self.ctx.config.data_dir))  # noqa: S606 - local folder
        btns.addWidget(save)
        btns.addWidget(open_dir)
        btns.addStretch(1)
        card.layout_.addLayout(btns)
        self.data_lbl = muted("")
        card.layout_.addWidget(self.data_lbl)
        inner = QWidget()
        inner.setObjectName("Page")
        page = QVBoxLayout(inner)
        page.setContentsMargins(0, 0, 0, 0)
        page.addWidget(card)
        page.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        self.body.addWidget(scroll, 1)

    def refresh(self) -> None:
        c = self.ctx.config
        self.operator.setText(c.operator_name)
        self.adb.setText(c.adb_path)
        self.chunk.setValue(c.chunk_size // MiB)
        self.jpeg.setValue(c.jpeg_max_bytes // MiB)
        self.png.setValue(c.png_max_bytes // MiB)
        self.pdf.setValue(c.pdf_max_bytes // MiB)
        self.zip.setValue(c.zip_max_bytes // MiB)
        self.mp4.setValue(c.mp4_max_bytes // MiB)
        self.wav.setValue(c.wav_max_bytes // MiB)
        self.lookahead.setValue(c.pdf_update_lookahead // MiB)
        self.decode.setValue(c.max_decode_bytes // MiB)
        self.same_volume.setChecked(c.allow_same_volume_export)
        self.data_lbl.setText(f"Data folder (database, logs, settings): {c.data_dir}")

    def _browse_adb(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Locate adb.exe", "", "adb (adb.exe adb);;All files (*)")
        if path:
            self.adb.setText(path)

    def save(self) -> None:
        c = self.ctx.config
        c.operator_name = self.operator.text().strip() or c.operator_name
        c.adb_path = self.adb.text().strip()
        c.chunk_size = self.chunk.value() * MiB
        c.jpeg_max_bytes = self.jpeg.value() * MiB
        c.png_max_bytes = self.png.value() * MiB
        c.pdf_max_bytes = self.pdf.value() * MiB
        c.zip_max_bytes = self.zip.value() * MiB
        c.mp4_max_bytes = self.mp4.value() * MiB
        c.wav_max_bytes = self.wav.value() * MiB
        c.pdf_update_lookahead = self.lookahead.value() * MiB
        c.max_decode_bytes = self.decode.value() * MiB
        c.allow_same_volume_export = self.same_volume.isChecked()
        c.save()
        self.ctx.cases.operator = c.operator_name
        self.ctx.repo.ensure_operator(c.operator_name)
        self.ctx.android.reset_client()
        self.ctx.repo.audit(None, "settings_changed", c.operator_name,
                            {"allow_same_volume_export": c.allow_same_volume_export, "adb_path": c.adb_path})
        QMessageBox.information(self, "Settings", "Settings saved.")
