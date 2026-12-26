"""Reusable presentation widgets and formatting helpers."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget, QTextBrowser,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from recoverx.ui.theme import STATUS_COLORS


def human_size(n: int | None) -> str:
    if n is None:
        return "-"
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


class Page(QWidget):
    """Base page with a title, subtitle and a body layout."""

    def __init__(self, title: str, subtitle: str = "") -> None:
        super().__init__()
        self.setObjectName("Page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 22)
        outer.setSpacing(14)
        t = QLabel(title)
        t.setObjectName("PageTitle")
        outer.addWidget(t)
        if subtitle:
            s = QLabel(subtitle)
            s.setObjectName("PageSubtitle")
            s.setWordWrap(True)
            outer.addWidget(s)
        self.body = QVBoxLayout()
        self.body.setSpacing(12)
        outer.addLayout(self.body, 1)

    def refresh(self) -> None:
        """Called whenever the page becomes visible."""


class Card(QFrame):
    def __init__(self, title: str | None = None) -> None:
        super().__init__()
        self.setObjectName("Card")
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(16, 14, 16, 14)
        self.layout_.setSpacing(8)
        if title:
            lbl = QLabel(title)
            lbl.setObjectName("SectionTitle")
            self.layout_.addWidget(lbl)


class StatCard(QFrame):
    def __init__(self, label: str) -> None:
        super().__init__()
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        self.value = QLabel("-")
        self.value.setObjectName("StatValue")
        cap = QLabel(label)
        cap.setObjectName("StatLabel")
        lay.addWidget(self.value)
        lay.addWidget(cap)

    def set(self, value: object) -> None:
        self.value.setText(str(value))


class Banner(QFrame):
    """Highlighted explanation box (warning = orange, info = blue)."""

    def __init__(self, text: str = "", *, info: bool = False) -> None:
        super().__init__()
        self.setObjectName("InfoBanner" if info else "Banner")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        self.label = QLabel(text)
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.label)

    def set_text(self, text: str) -> None:
        self.label.setText(text)


def section(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("SectionTitle")
    return lbl


def muted(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("Muted")
    lbl.setWordWrap(True)
    return lbl


def make_table(headers: Sequence[str], *, stretch_last: bool = True) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(list(headers))
    t.setAlternatingRowColors(True)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.verticalHeader().setVisible(False)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    t.horizontalHeader().setStretchLastSection(stretch_last)
    t.setWordWrap(False)
    return t


def item(text: object, *, status: str | None = None, data: object = None, align_right: bool = False) -> QTableWidgetItem:
    it = QTableWidgetItem("" if text is None else str(text))
    if status and status in STATUS_COLORS:
        it.setForeground(QColor(STATUS_COLORS[status]))
    if data is not None:
        it.setData(Qt.ItemDataRole.UserRole, data)
    if align_right:
        it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return it


_MEASURED_ROWS = 200  # rows looked at to find the column widths; measuring thousands blocks the window


def fill_table(table: QTableWidget, rows: Sequence[Sequence[QTableWidgetItem]]) -> None:
    table.setSortingEnabled(False)
    table.setUpdatesEnabled(False)
    try:
        table.setRowCount(len(rows))
        for r, cells in enumerate(rows):
            for c, cell in enumerate(cells):
                table.setItem(r, c, cell)
    finally:
        table.setUpdatesEnabled(True)
    header = table.horizontalHeader()
    header.setResizeContentsPrecision(_MEASURED_ROWS)
    table.resizeColumnsToContents()
    if header.stretchLastSection():  # re-apply: resizing to contents shrinks the last column and leaves a gap
        header.setStretchLastSection(False)
        header.setStretchLastSection(True)



def local_time(utc: str) -> str:
    """A stored UTC time as date and time of this computer."""
    return datetime.fromisoformat(utc).astimezone().strftime("%Y-%m-%d %H:%M")


class StatusLabel(QLabel):
    """Takes no room while it has nothing to say."""

    def __init__(self) -> None:
        super().__init__()
        self.setWordWrap(True)
        self.setVisible(False)

    def setText(self, text: str) -> None:  # noqa: N802 - Qt name
        super().setText(text)
        self.setVisible(bool(text))


def emphasize(btn: QPushButton, on: bool) -> None:
    """Orange for the next step, plain otherwise."""
    name = "Primary" if on else ""
    if btn.objectName() != name:
        btn.setObjectName(name)
        btn.style().unpolish(btn)
        btn.style().polish(btn)


class DetailsToggle(QPushButton):
    """"Show details" switch: the widgets given to it are hidden until it is pressed."""

    def __init__(self, *widgets: QWidget, label: str = "details") -> None:
        super().__init__()
        self.setObjectName("Link")
        self.setCheckable(True)
        self._label, self._widgets = label, list(widgets)
        self.toggled.connect(self._apply)
        self._apply(False)

    def _apply(self, on: bool) -> None:
        self.setText(f"Hide {self._label} ▴" if on else f"Show {self._label} ▾")
        for w in self._widgets:
            w.setVisible(on)


class RichText(QTextBrowser):
    """Read-only rich text that wraps to its width and scrolls vertically (QLabel-like ``setText`` / ``text``)."""

    def __init__(self, html: str = "", max_height: int | None = None) -> None:
        super().__init__()
        self.setOpenExternalLinks(True)
        self.setFrameShape(QTextBrowser.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet("QTextBrowser { background: transparent; }")
        self.viewport().setAutoFillBackground(False)
        if max_height:
            self.setMaximumHeight(max_height)
        self.setText(html)

    def setText(self, html: str) -> None:  # noqa: N802 - QLabel-compatible name
        self.setHtml(html)

    def text(self) -> str:
        return self.toPlainText()
