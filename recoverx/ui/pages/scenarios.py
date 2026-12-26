""""How was the data lost?": pick a situation, get an honest outlook and the right RecoverX screen.

The outlook uses the same qualitative feasibility labels as the scan screens. No percentages and no promises:
each scenario states what RecoverX can do, what no tool can do, and what to do right now.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from recoverx.analysis.feasibility import FeasibilityLabel
from recoverx.ui.context import AppContext
from recoverx.ui.scenario_art import draw_phone
from recoverx.ui.theme import ACCENT, BORDER, CHARCOAL, CHARCOAL_2, FEASIBILITY_COLORS, MUTED, TEXT
from recoverx.ui.widgets import Card, Page, muted

F = FeasibilityLabel


@dataclass(frozen=True)
class Route:
    label: str
    page: str  # main-window page key
    arg: object = None


@dataclass(frozen=True)
class Scenario:
    key: str
    title: str
    outlook: FeasibilityLabel
    summary: str
    can: list[str] = field(default_factory=list)
    cannot: list[str] = field(default_factory=list)
    now: list[str] = field(default_factory=list)
    routes: list[Route] = field(default_factory=list)


TO_DELETED = Route("Open Android → Recently deleted", "android", "deleted")
TO_CURRENT = Route("Open Android → Current files", "android", "current")
TO_PREVIEWS = Route("Open Android → Deleted photo search", "android", "search")
TO_HELP = Route("What can I do without the screen?", "android", "help")
TO_SD = Route("Open SD Card Recovery", "sd")
TO_BACKUP = Route("Backup Analyzer (planned)", "backup")

SCENARIOS: list[Scenario] = [
    Scenario(
        "accidental_deletion", "Accidental Deletion", F.POSSIBLE_WITH_LIMITATIONS,
        "Good chances while the files are still in a trash or recycle bin, or on a removable SD card that has not been "
        "written to since.",
        can=["Find files in Android's own trash (Android 11+, kept about 30 days) and in app recycle bins in shared "
             "storage, and copy them out read-only with their original names.",
             "Find small previews (thumbnails) of deleted photos in shared storage – checked against the gallery, so "
             "photos you still have are not shown as deleted.",
             "On an SD card: read a read-only image of the card's filesystem for deleted files with their names "
             "(Quick Scan) and search its free space for photos, videos, documents and audio (Deep Scan)."],
        cannot=["Files deleted permanently from the phone's internal storage (trash emptied or older than about "
                "30 days): file-based encryption and TRIM make them unreadable over USB, for any tool.",
                "Gallery recycle bins kept in private app storage (several Infinix, Tecno, itel, Xiaomi and Samsung "
                "versions): restore those on the phone first."],
        now=["Stop taking photos and installing apps: new data can overwrite deleted data.",
             "Check the phone's Gallery → Recently deleted and the owner's Google Photos trash."],
        routes=[TO_DELETED, TO_PREVIEWS, TO_SD],
    ),
    Scenario(
        "no_backup", "Without Backup", F.POSSIBLE_WITH_LIMITATIONS,
        "No backup is needed to copy what is still on the phone or the card. Recovering what is gone depends on how "
        "it was lost; see the other situations.",
        can=["Copy current photos, videos, music, downloads and documents from shared storage over USB debugging "
             "(DCIM, Pictures, Download, Documents, …), hashed and listed in a manifest.",
             "Recover recently deleted items still in a trash, search for previews of deleted photos, and scan SD "
             "card images."],
        cannot=["Read app-private data (chat databases, app settings) without a backup: Android does not expose it "
                "over USB, and RecoverX does not root phones or bypass security.",
                "Restore anything from a cloud account: RecoverX works locally only."],
        now=["Make a copy of what is still there today, before anything else goes wrong."],
        routes=[TO_CURRENT, TO_DELETED, TO_PREVIEWS],
    ),
    Scenario(
        "water_damage", "Water Damage", F.POSSIBLE_WITH_LIMITATIONS,
        "If the phone still starts and the computer was allowed for USB debugging, copy the data now. If it does "
        "not start, the internal storage needs a repair shop first.",
        can=["Copy shared storage from a phone that still powers on and shows as authorized.",
             "Remove the SD card, dry it, image it read-only with an imaging tool, and scan the image."],
        cannot=["Repair the board or read the memory chip directly. On modern phones the internal storage is "
                "encrypted with keys tied to that phone, so a dead phone must be repaired to boot again first."],
        now=["Switch it off and do not charge it. Do not use rice; let a repair shop clean and dry it.",
             "Take the SD card out before the repair."],
        routes=[TO_CURRENT, TO_SD],
    ),
    Scenario(
        "virus", "Virus Attack", F.POSSIBLE_WITH_LIMITATIONS,
        "Files the malware only hid or deleted are treated like an accidental deletion. Files it encrypted are a "
        "different case.",
        can=["Copy the files that are still there, and recover deleted ones still in a trash or on an SD card.",
             "Validate recovered photos and PDFs, so damaged files are labelled, not presented as good."],
        cannot=["Decrypt files locked by ransomware.",
                "Remove malware: RecoverX is not an antivirus. Clean the phone with a security app after copying."],
        now=["Disconnect the phone from Wi-Fi and mobile data, and do not pay a ransom."],
        routes=[TO_CURRENT, TO_DELETED, TO_PREVIEWS, TO_SD],
    ),
    Scenario(
        "black_screen", "Black Screen", F.POSSIBLE_WITH_LIMITATIONS,
        "A phone with a dead display often still runs. If USB debugging was on and this computer was allowed "
        "before, RecoverX can copy the data without the screen.",
        can=["Detect the phone, read its info and copy shared storage while the screen stays black."],
        cannot=["Accept the \"Allow USB debugging?\" prompt for you: if this computer was never allowed, someone "
                "must see the screen (repair it, or use an external display or USB mouse if the phone supports it).",
                "Unlock the phone: RecoverX never bypasses the lock screen."],
        now=["Look for a backup first: sign in at photos.google.com with the owner's account.",
             "If the phone still rings or vibrates, do not restart it: after a restart its data stays encrypted until "
             "the PIN is entered. Connect it to a computer it already trusts.",
             "Only if it shows no sign of life: charge it, then hold the power button for about 10 seconds."],
        routes=[TO_HELP, TO_CURRENT, TO_SD],
    ),
    Scenario(
        "broken_screen", "Screen Broken", F.POSSIBLE_WITH_LIMITATIONS,
        "Cracked glass rarely touches the data. What matters is whether the phone can still be unlocked and USB "
        "debugging can be allowed.",
        can=["Copy shared storage and recently deleted items once the phone shows as authorized.",
             "Image and scan the SD card from another card reader."],
        cannot=["Tap the screen for you: if touch is dead and debugging was never allowed, the screen must be "
                "repaired, or a USB mouse used through an OTG adapter."],
        now=["Look for a backup first: sign in at photos.google.com with the owner's account.",
             "Do not restart the phone: after a restart its data stays encrypted until the PIN is entered.",
             "Protect the glass with tape so it does not break further while you work.",
             "If the screen must be replaced, tell the shop not to reset the phone."],
        routes=[TO_HELP, TO_CURRENT, TO_SD],
    ),
    Scenario(
        "os_crash", "OS Crash / Update", F.LOW,
        "A failed update or boot loop leaves the data in place but locks it inside an encrypted system that is not "
        "running. The fix is getting the phone to boot again without wiping it.",
        can=["Show the phone's state (for example \"recovery\") and copy data as soon as it boots normally again.",
             "Scan the SD card, which an update does not touch."],
        cannot=["Read internal storage from recovery or fastboot mode on a stock phone.",
                "Repair or reinstall Android."],
        now=["Do not choose \"Wipe data / factory reset\" in recovery mode: that erases the data for good.",
             "Try a normal restart, then ask the manufacturer's service centre for a repair that keeps user data."],
        routes=[TO_CURRENT, TO_SD],
    ),
    Scenario(
        "rooted", "System Root", F.POSSIBLE_WITH_LIMITATIONS,
        "Rooting or a custom ROM does not change what RecoverX reads: it uses standard USB debugging and nothing "
        "more.",
        can=["Copy shared storage and recently deleted items in the same way as on any phone."],
        cannot=["Use root to read raw partitions or app-private data: RecoverX does not do that, by design.",
                "Undo a botched root or a bad custom ROM."],
        now=["If the phone stopped booting after rooting, see \"OS Crash / Update\": do not wipe it."],
        routes=[TO_CURRENT, TO_DELETED],
    ),
    Scenario(
        "factory_reset", "Factory Reset", F.NOT_ACCESSIBLE,
        "On modern encrypted Android phones a factory reset destroys the encryption keys. The old data cannot be "
        "read again, by RecoverX or any other tool.",
        can=["Scan the SD card if it was in the phone and was not formatted with it.",
             "Copy what you restore from backups back onto the phone."],
        cannot=["Recover internal storage from before the reset. Anyone promising this on a modern phone is not "
                "telling the truth."],
        now=["Sign in with the owner's Google account on the phone and check what it offers to restore.",
             "Look for copies on computers, messaging apps and cloud storage."],
        routes=[TO_SD, TO_BACKUP],
    ),
    Scenario(
        "sd_card", "SD Card Formatted", F.FAVORABLE,
        "This is RecoverX's strongest case: a quick format or a corrupted card usually leaves photos and documents "
        "in place.",
        can=["Read a read-only image of the card: Quick Scan finds deleted files with their names where the card's "
             "records still exist, Deep Scan finds photos, videos, documents and audio in free space without them."],
        cannot=["Bring back names and folders that a format has erased.",
                "Rebuild fragmented files, or recover after a full format or after new files were written.",
                "Read the card directly: create the image first with a dedicated imaging tool."],
        now=["Stop using the card, and do not run \"repair\" or format it again.",
             "Image it to another drive, then add the image in SD Card Recovery."],
        routes=[TO_SD],
    ),
    Scenario(
        "lost_stolen", "Lost or Stolen", F.NOT_ACCESSIBLE,
        "Without the phone there is nothing to connect to. What can be saved is what was copied somewhere else.",
        can=["Analyse backups you already have (planned), and scan an SD card you kept or that was in another "
             "device."],
        cannot=["Reach a phone that is not physically connected, or track or unlock it."],
        now=["Use the manufacturer's or Google's find-my-device service to lock or erase it, and report it.",
             "Check the owner's cloud accounts and computers for copies."],
        routes=[TO_BACKUP],
    ),
    Scenario(
        "locked", "Forgot Lock / PIN", F.NOT_ACCESSIBLE,
        "RecoverX only works on phones the owner can unlock. It never bypasses a lock screen or Android encryption.",
        can=["Copy data as soon as the owner unlocks the phone and allows USB debugging."],
        cannot=["Remove, guess or bypass a PIN, pattern or password.",
                "Read data from a locked phone: until it is unlocked, the data stays encrypted."],
        now=["Try the owner's account recovery options; a reset without unlocking erases the data."],
        routes=[],
    ),
]


class ScenarioTile(QWidget):
    """A clickable tile: title on top, phone drawing below, cut off by the tile's bottom edge."""

    activated = Signal(str)

    def __init__(self, scenario: Scenario) -> None:
        super().__init__()
        self.scenario = scenario
        self.selected = False
        self._hover = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(190)
        self.setFixedHeight(200)
        self.setAccessibleName(scenario.title)
        self.setToolTip(scenario.summary)

    def sizeHint(self) -> QSize:
        return QSize(240, 200)

    def set_selected(self, on: bool) -> None:
        self.selected = on
        self.update()

    def enterEvent(self, event) -> None:
        self._hover = True
        self.update()

    def leaveEvent(self, event) -> None:
        self._hover = False
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.activated.emit(self.scenario.key)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.activated.emit(self.scenario.key)
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        shape = QPainterPath()
        shape.addRoundedRect(r, 14, 14)
        p.fillPath(shape, QColor(CHARCOAL_2 if (self._hover or self.selected) else CHARCOAL))
        p.save()
        p.setClipPath(shape)
        phone_w = min(124.0, r.width() * 0.56)
        draw_phone(p, QRectF(r.center().x() - phone_w / 2, r.top() + 50, phone_w, 230), self.scenario.key)
        p.restore()

        title = QFont(self.font())
        title.setPointSizeF(10.5)
        title.setWeight(QFont.Weight.DemiBold)
        p.setFont(title)
        p.setPen(QColor(TEXT))
        p.drawText(QRectF(r.left() + 8, r.top() + 12, r.width() - 16, 24), Qt.AlignmentFlag.AlignCenter,
                   self.scenario.title)

        edge = ACCENT if (self.selected or self.hasFocus()) else ("#46536a" if self._hover else BORDER)
        p.setPen(QPen(QColor(edge), 2 if self.selected else 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(shape)
        p.end()


def _bullets(items: list[str]) -> str:
    if not items:
        return ""
    return "<ul style='margin-left:-22px'>" + "".join(f"<li style='margin-bottom:4px'>{t}</li>" for t in items) + "</ul>"


class ScenarioDetail(Card):
    """Outlook, what works, what does not, first steps, and buttons to the right screen."""

    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        head = QHBoxLayout()
        self.title = QLabel()
        self.title.setStyleSheet("font-size:14pt; font-weight:600;")
        self.chip = QLabel()
        head.addWidget(self.title)
        head.addSpacing(10)
        head.addWidget(self.chip)
        head.addStretch(1)
        self.layout_.addLayout(head)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.layout_.addWidget(self.summary)

        cols = QHBoxLayout()
        cols.setSpacing(14)
        self.can = self._column(cols, "What RecoverX can do", "#4caf7d")
        self.cannot = self._column(cols, "What is not possible", "#e05d5d")
        self.now = self._column(cols, "Do this now", ACCENT)
        self.layout_.addLayout(cols)

        self.buttons = QHBoxLayout()
        self.layout_.addLayout(self.buttons)
        self.route_btns: list[QPushButton] = []

    def _column(self, parent: QHBoxLayout, heading: str, color: str) -> QLabel:
        box = QFrame()
        box.setStyleSheet(f"QFrame {{ background:#18202d; border:1px solid {BORDER}; border-top:3px solid {color}; "
                          f"border-radius:8px; }} QLabel {{ border:none; background:transparent; }}")
        v = QVBoxLayout(box)
        v.setContentsMargins(14, 10, 14, 8)
        h = QLabel(heading)
        h.setStyleSheet("font-weight:600;")
        v.addWidget(h)
        body = QLabel()
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.RichText)
        body.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        v.addWidget(body, 1)
        parent.addWidget(box, 1)
        return body

    def show_scenario(self, s: Scenario) -> None:
        self.title.setText(s.title)
        color = FEASIBILITY_COLORS[s.outlook.value]
        self.chip.setText(f"Outlook: {s.outlook.label}")
        self.chip.setStyleSheet(f"color:{color}; border:1px solid {color}; border-radius:10px; padding:2px 10px; "
                                f"font-weight:600;")
        self.summary.setText(s.summary)
        self.can.setText(_bullets(s.can))
        self.cannot.setText(_bullets(s.cannot))
        self.now.setText(_bullets(s.now))
        while self.buttons.count():
            w = self.buttons.takeAt(0).widget()
            if w is not None:
                w.hide()  # deleteLater only runs on the next event-loop pass
                w.deleteLater()
        self.route_btns = []
        for i, route in enumerate(s.routes):
            b = QPushButton(route.label)
            if i == 0:
                b.setObjectName("Primary")
            b.clicked.connect(lambda _=False, r=route: self.ctx.navigate.emit(r.page, r.arg))
            self.buttons.addWidget(b)
            self.route_btns.append(b)
        if not s.routes:
            note = QLabel("No RecoverX screen applies until the owner unlocks the phone.")
            note.setStyleSheet(f"color:{MUTED};")
            self.buttons.addWidget(note)
        self.buttons.addStretch(1)


class ScenariosPage(Page):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__("No Matter How You Lost It",
                         "Choose what happened to the phone or card. RecoverX tells you honestly what can be "
                         "recovered, what cannot, what to do right now, and opens the right screen.")
        self.ctx = ctx
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        inner.setObjectName("Page")
        v = QVBoxLayout(inner)
        v.setContentsMargins(0, 0, 8, 0)
        v.setSpacing(16)

        grid = QGridLayout()
        grid.setSpacing(16)
        self.tiles: dict[str, ScenarioTile] = {}
        for i, s in enumerate(SCENARIOS):
            tile = ScenarioTile(s)
            tile.activated.connect(self.select)
            grid.addWidget(tile, i // 4, i % 4)
            self.tiles[s.key] = tile
        v.addLayout(grid)

        self.detail = ScenarioDetail(ctx)
        v.addWidget(self.detail)
        v.addWidget(muted("Outlooks are general guidance for each situation, not a measurement of a specific phone "
                          "or card. After connecting a device or adding a card image, RecoverX shows a feasibility "
                          "assessment based on what it actually observes."))
        v.addStretch(1)
        scroll.setWidget(inner)
        self.scroll = scroll
        self.body.addWidget(scroll, 1)
        self.select(SCENARIOS[0].key, scroll_to=False)

    def select(self, key: str, scroll_to: bool = True) -> None:
        for k, tile in self.tiles.items():
            tile.set_selected(k == key)
        self.current = next(s for s in SCENARIOS if s.key == key)
        self.detail.show_scenario(self.current)
        if scroll_to:
            self.scroll.ensureWidgetVisible(self.detail, 0, 0)
