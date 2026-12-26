"""Home: one question and a few large choices. Everything else is behind them or under "More"."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from recoverx.services.case_service import Case
from recoverx.ui.context import AppContext
from recoverx.ui.scenario_art import draw_phone
from recoverx.ui.widgets import Page, local_time, muted

# (key, drawing, title, text, page, tab)
CHOICES = (
    ("deleted", "accidental_deletion", "Recently deleted files", "Get back files that are still in the phone's trash.",
     "android", "deleted"),
    ("photos", "photo", "Deleted photos", "Look for traces of photos that are no longer in the gallery.",
     "android", "search"),
    ("copy", "folder", "Copy files from a phone", "Save photos, videos and documents to this computer.",
     "android", "current"),
    ("card", "sd_card", "Memory card or USB drive", "Find deleted files, even after a quick format.", "sd", None),
)


class _Picture(QWidget):
    """The top of a drawn phone, cut off at the bottom edge."""

    def __init__(self, drawing: str) -> None:
        super().__init__()
        self._drawing = drawing
        self.setFixedSize(QSize(92, 104))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.scale(0.72, 0.72)
        draw_phone(p, QRectF(3, 3, 118, 230), self._drawing)
        p.end()


class ChoiceCard(QFrame):
    """A large button with a picture, a title and one sentence."""

    clicked = Signal()

    def __init__(self, drawing: str, title: str, text: str) -> None:
        super().__init__()
        self.setObjectName("Choice")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(title)
        self.setAccessibleDescription(text)
        self.setMinimumHeight(136)
        self.setMaximumHeight(170)
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 14, 20, 14)
        row.setSpacing(18)
        row.addWidget(_Picture(drawing))
        col = QVBoxLayout()
        col.setSpacing(4)
        head = QLabel(title)
        head.setObjectName("ChoiceTitle")
        head.setWordWrap(True)
        col.addStretch(1)
        col.addWidget(head)
        col.addWidget(muted(text))
        col.addStretch(1)
        row.addLayout(col, 1)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
        else:
            super().keyPressEvent(event)


class HomePage(Page):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__("What do you want to get back?", "Choose one. RecoverX only reads your phone or card and never "
                                                          "changes it.")
        self.ctx = ctx
        grid = QGridLayout()
        grid.setSpacing(16)
        self.cards: dict[str, ChoiceCard] = {}
        for i, (key, drawing, title, text, page, tab) in enumerate(CHOICES):
            card = ChoiceCard(drawing, title, text)
            card.clicked.connect(lambda p=page, t=tab: self.ctx.navigate.emit(p, t))
            grid.addWidget(card, i // 2, i % 2)
            self.cards[key] = card
        self.body.addSpacing(8)
        self.body.addLayout(grid)
        self.body.addSpacing(8)
        row = QHBoxLayout()
        row.addWidget(QLabel("Broken screen, water damage, factory reset, forgotten PIN?"))
        self.help_btn = QPushButton("See what is possible")
        self.help_btn.clicked.connect(lambda: self.ctx.navigate.emit("scenarios", None))
        row.addWidget(self.help_btn)
        row.addStretch(1)
        self.body.addLayout(row)
        self.continue_btn = QPushButton()
        self.continue_btn.clicked.connect(self.continue_last)
        self.continue_btn.setVisible(False)
        last = QHBoxLayout()
        last.addWidget(self.continue_btn)
        last.addStretch(1)
        self.body.addLayout(last)
        self.body.addWidget(muted("Good to know: stop using the phone or card now, because new files can overwrite deleted "
                                  "ones. Files deleted permanently from a phone's internal storage are encrypted; no "
                                  "program can read them over USB."))
        self.body.addStretch(1)

    def _last_case(self) -> Case | None:
        """The newest open case, offered only while none is active (after a start of RecoverX)."""
        if self.ctx.active_case is not None:
            return None
        return next((c for c in self.ctx.cases.list_cases() if c.is_authorized), None)

    def refresh(self) -> None:
        case = self._last_case()
        self.continue_btn.setVisible(case is not None)
        if case is not None:
            self.continue_btn.setText(f"Continue last session: {case.customer_reference}, {local_time(case.created_at)}")

    def continue_last(self) -> None:
        case = self._last_case()
        if case is not None:
            self.ctx.set_active_case(case)
            self.ctx.navigate.emit("results", None)
