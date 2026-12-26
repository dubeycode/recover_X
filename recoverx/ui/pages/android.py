"""Android Devices: detection, device info, shared-storage folder export, recently deleted items, deleted-photo search
(compared with the gallery) and Device Analysis (read-only probes of how deep recovery can go)."""

from __future__ import annotations

from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPixmap, QPolygon
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QListView, QListWidget, QListWidgetItem, QMessageBox,
    QPlainTextEdit, QProgressBar, QSizePolicy, QPushButton, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

from recoverx.adb import platform_tools
from recoverx.adb.deleted_items import DeletedItem, DeletedSource
from recoverx.adb.device_manager import AndroidDevice, DeviceInfo, DeviceState
from recoverx.analysis.feasibility import assess_android_adb
from recoverx.ui.context import AppContext
from recoverx.ui.widgets import Banner, Card, Page, RichText, fill_table, human_size, item, make_table, muted
from recoverx.ui.workers import Task, start_task

GALLERY_HINT = (
    "Deleted in the phone's own Gallery app and not listed? Many gallery apps (Infinix, Tecno, itel, some Xiaomi and "
    "Samsung versions) keep their recycle bin in private app storage that USB cannot read: on the phone open "
    "Gallery → Recently deleted → Restore, then copy it from the Current files tab.")
NOTHING_DELETED_FOUND = (
    "Nothing found in Android's trash or in app recycle bins. Files deleted permanently, or already removed from "
    "the trash, cannot be read on this phone. Check the owner's Google Photos trash, cloud backups or SD card. "
    + GALLERY_HINT)
SEARCH_INTRO = (
    "Logical search (files the phone still holds, read over USB): Android's trash, app recycle bins, thumbnails and "
    "hidden image caches in shared storage. Every image is compared with the phone's gallery: a preview whose photo "
    "is no longer in the gallery is evidence of a deleted photo; copies of photos that still exist are hidden by "
    "default. Previews are small – the full-size photo cannot be rebuilt from them. App-private storage is not read.")
MAX_GRID_ITEMS = 600  # icons shown in the grid; every file is still saved to disk
TILE = 104  # grid thumbnail size in pixels
SEGMENTS = (
    ("deleted", "Deleted", "Evidence of deletion: copies kept in a trash / recycle bin, and previews whose photo is "
                           "no longer in the gallery."),
    ("unproven", "Not in gallery", "Images the gallery does not list (e.g. WhatsApp statuses never saved). Not proof "
                                   "that anything was deleted."),
    ("gallery", "In gallery", "Copies of photos that still exist on the phone."),
    ("all", "All", "Everything the search kept."),
)
EMPTY_SEGMENT = {
    "deleted": "No evidence of deleted photos was found in shared storage. Permanently deleted photos in internal "
               "storage cannot be read over USB (see Device analysis).",
    "unproven": "Nothing outside the gallery was found.",
    "gallery": "No copies of gallery photos were found.",
    "all": "The search kept no files.",
}
ANDROID_NOTICE = ("<b>USB reads files the phone still holds.</b> Permanently deleted files in internal storage are "
                  "encrypted – <i>Device analysis</i> shows the phone's own answer. ⓘ")

SETUP_TEXT = (
    "To talk to a phone, RecoverX needs <b>adb</b>, a free program from Google. It is not on this computer yet.<br><br>"
    f"RecoverX can download it now from Google (dl.google.com, {platform_tools.SIZE / 1e6:.0f} MB, only once). Nothing "
    "else is installed, administrator rights are not needed, and no data from this computer or a phone is sent.<br><br>"
    f"By downloading you accept <a href='{platform_tools.TERMS_URL}'>Google's Android SDK terms</a>.")
HELP_HTML = """
<h3>1. Normal phone: allow USB debugging once</h3>
<ol>
<li>On the phone: Settings → About phone → tap <b>Build number</b> 7 times.</li>
<li>Settings → Developer options → switch on <b>USB debugging</b>. (Some phones: Settings → System.)</li>
<li>Connect a USB <i>data</i> cable and unlock the phone.</li>
<li>Tick <b>Always allow from this computer</b> and tap <b>Allow</b>. The phone then remembers this
computer (newer versions forget it after some days without use).</li>
<li>Click <b>Refresh devices</b>. Switch USB debugging off when you are finished.</li>
</ol>
<p>Phone not listed? Try another cable or USB port. Some brands need
<a href='https://developer.android.com/studio/run/oem-usb'>their USB driver</a>.</p>
<h3>2. You do not want USB debugging</h3>
<p>Files that are <b>still on the phone</b> can be copied without RecoverX: connect and unlock the phone, choose
<b>File transfer</b> in its USB notification, open the phone in Windows File Explorer and copy the folders <b>DCIM</b>,
<b>Pictures</b> and <b>Download</b>. For deleted photos, look on the phone in Gallery → Recently deleted and in the
Google Photos trash. The searches on this page need USB debugging.</p>
<h3>3. Broken or black screen</h3>
<p><b>First, without the phone:</b> sign in at <a href='https://photos.google.com'>photos.google.com</a> with the
owner's account; the photos may be backed up. An SD card can be taken out and read separately.</p>
<p><b>Do not restart a phone that still runs.</b> After a restart its data stays encrypted until the PIN is entered.</p>
<ul>
<li><b>This computer was allowed before:</b> connect the phone and click Refresh devices. The screen is not needed, but
after a restart the phone must be unlocked once.</li>
<li><b>Picture works, touch does not:</b> connect a USB mouse with an OTG adapter, unlock the phone, then use section 1
or 2.</li>
<li><b>Touch works, no picture:</b> some phones show their screen on a monitor through USB-C to HDMI. Many cheaper
phones cannot.</li>
<li><b>Neither works and this computer was never allowed:</b> no program can switch USB debugging on from outside.
Have the screen replaced; that normally does not touch the data. Tell the shop <b>not to reset</b> the phone.</li>
</ul>
<p>RecoverX never bypasses a screen lock. The owner's PIN is always needed.</p>
"""


class ActivityLog(QPlainTextEdit):
    """Session log (hidden by default); its newest line is mirrored in a one-line status label."""

    def __init__(self, status: QLabel) -> None:
        super().__init__()
        self.setReadOnly(True)
        self._status = status

    def appendPlainText(self, text: str) -> None:  # noqa: N802 - Qt name
        super().appendPlainText(text)
        last = text.strip().splitlines()[-1] if text.strip() else ""
        self._status.setText(last)
        self._status.setToolTip(text)


def _tile_icon(it) -> QIcon:
    """The image itself for photos; a drawn tile (play symbol / type) for videos and other files."""
    if it.kind == "photo":
        pix = QPixmap(str(it.local_path))
        if not pix.isNull():
            return QIcon(pix.scaled(TILE, TILE, Qt.AspectRatioMode.KeepAspectRatio,
                                    Qt.TransformationMode.SmoothTransformation))
    pix = QPixmap(TILE, TILE)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#232d3d"))
    p.setPen(QColor("#2c3748"))
    p.drawRoundedRect(1, 1, TILE - 2, TILE - 2, 10, 10)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#e07b39"))
    if it.kind == "video":
        c = TILE // 2
        p.drawPolygon(QPolygon([QPoint(c - 12, c - 22), QPoint(c - 12, c + 10), QPoint(c + 16, c - 6)]))
    p.setPen(QColor("#e6e9ef"))
    font = p.font()
    font.setPointSize(9)
    font.setBold(True)
    p.setFont(font)
    p.drawText(pix.rect().adjusted(0, TILE // 2 + 14, 0, 0), Qt.AlignmentFlag.AlignHCenter,
               (it.file_type or it.kind).upper())
    p.end()
    return QIcon(pix)


def default_destination() -> Path:
    """Where phone copies go unless the user picks another folder (on this PC, never on the phone)."""
    return Path.home() / "Documents" / "RecoverX"


def erase_text(it: DeletedItem, now: float | None = None) -> str:
    if it.erase_after is None:
        return "Decided by the app"
    now = datetime.now().timestamp() if now is None else now
    if it.erase_after <= now:
        return "Overdue: may vanish any time"
    days = int((it.erase_after - now) // 86400)
    return f"{datetime.fromtimestamp(it.erase_after).strftime('%d %b %Y')} ({days} day{'s' if days != 1 else ''} left)"


class AndroidPage(Page):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__("Android Devices", "Copy files from a phone with USB debugging, recover items still in its "
                                            "trash, find deleted photos and check what the phone allows.")
        self.ctx = ctx
        self.devices: list[AndroidDevice] = []
        self.info: DeviceInfo | None = None
        self.task: Task | None = None
        self.deleted: list[DeletedItem] = []
        self.search_result = None

        a = assess_android_adb()
        notice = Banner(ANDROID_NOTICE)
        notice.setToolTip("\n\n".join(a.reasons))
        self.body.addWidget(notice)
        self.body.setSpacing(10)

        row = QHBoxLayout()
        left = Card("Connected devices")
        self.adb_lbl = muted("")
        left.layout_.addWidget(self.adb_lbl)
        self.setup_btn = QPushButton("Set up phone connection")
        self.setup_btn.setObjectName("Primary")
        self.setup_btn.clicked.connect(self.setup_adb)
        left.layout_.addWidget(self.setup_btn)
        self.table = make_table(["Serial", "State", "Model (from adb)"])
        self.table.itemSelectionChanged.connect(self._selection_changed)
        left.layout_.addWidget(self.table)
        b = QHBoxLayout()
        self.refresh_btn = QPushButton("Refresh devices")
        self.refresh_btn.clicked.connect(self.refresh_devices)
        self.info_btn = QPushButton("Read device info")
        self.info_btn.clicked.connect(self.read_info)
        b.addWidget(self.refresh_btn)
        b.addWidget(self.info_btn)
        b.addStretch(1)
        left.layout_.addLayout(b)
        self.info_lbl = QLabel("Select an authorized device and read its info (requires an active case).")
        self.info_lbl.setWordWrap(True)
        left.layout_.addWidget(self.info_lbl)
        self.help_btn = QPushButton("No USB debugging? Broken screen?")
        self.help_btn.clicked.connect(self.show_help)
        left.layout_.addWidget(self.help_btn)
        left.setMinimumWidth(300)
        left.setMaximumWidth(400)
        row.addWidget(left, 1)

        right = Card("Copy from phone")
        self.tabs = QTabWidget()
        self.tabs.addTab(self._folders_tab(), "Current files")
        self.tabs.addTab(self._deleted_tab(), "Recently deleted")
        self.tabs.addTab(self._search_tab(), "Deleted photo search")
        self.tabs.addTab(self._analysis_tab(), "Device analysis")
        right.layout_.addWidget(self.tabs, 1)
        db = QHBoxLayout()
        self.dest_btn = QPushButton("Choose destination…")
        self.dest_btn.clicked.connect(self.choose_dest)
        self.dest_lbl = muted(f"Save to: {default_destination()}  (default – created on first use)")
        db.addWidget(self.dest_btn)
        db.addWidget(self.dest_lbl, 1)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(lambda: self.task and self.task.cancel())
        db.addWidget(self.cancel_btn)
        right.layout_.addLayout(db)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        right.layout_.addWidget(self.progress)
        sr = QHBoxLayout()
        self.status_lbl = muted("Ready.")
        self.status_lbl.setWordWrap(False)
        self.status_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)  # long paths: no resize
        self.log_btn = QPushButton("Log ▾")
        self.log_btn.setCheckable(True)
        self.log_btn.setToolTip("Show every message of this session")
        sr.addWidget(self.status_lbl, 1)
        sr.addWidget(self.log_btn)
        right.layout_.addLayout(sr)
        self.log = ActivityLog(self.status_lbl)
        self.log.setFixedHeight(96)
        self.log.setVisible(False)
        self.log_btn.toggled.connect(lambda on: (self.log.setVisible(on), self.log_btn.setText("Log ▴" if on else "Log ▾")))
        right.layout_.addWidget(self.log)
        row.addWidget(right, 3)
        self.body.addLayout(row, 1)
        self.dest: Path | None = None
        self._update_buttons()

    def _folders_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(muted("Files that exist on the phone now. Tick folders to copy. The storage root, Android/data "
                            "and Android/obb are never exported."))
        self.folders = QListWidget()
        lay.addWidget(self.folders, 1)
        fb = QHBoxLayout()
        self.load_btn = QPushButton("Load folders")
        self.load_btn.clicked.connect(self.load_folders)
        self.export_btn = QPushButton("Export selected folders")
        self.export_btn.setObjectName("Primary")
        self.export_btn.clicked.connect(self.export)
        fb.addWidget(self.load_btn)
        fb.addStretch(1)
        fb.addWidget(self.export_btn)
        lay.addLayout(fb)
        return w

    def _deleted_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(muted(
            "Files Android keeps in \"Recently deleted\" (about 30 days) or in an app's recycle bin. Read-only: the "
            "phone is not changed. Permanently deleted files cannot be read over USB."))
        self.deleted_table = make_table(["Original name", "Size", "Android erases on", "Kept by", "Folder"],
                                        stretch_last=False)
        # the folder column takes the space that is left and shortens long paths with "…" (full path in tooltip)
        self.deleted_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.deleted_table.horizontalHeader().setDefaultSectionSize(60)  # Qt keeps a stretched column at least this wide
        lay.addWidget(self.deleted_table, 1)
        self.deleted_lbl = muted("Click “Find deleted items” to search the selected phone.")
        lay.addWidget(self.deleted_lbl)
        bb = QHBoxLayout()
        self.scan_deleted_btn = QPushButton("Find deleted items")
        self.scan_deleted_btn.clicked.connect(self.scan_deleted)
        self.select_all_btn = QPushButton("Select all")
        self.select_all_btn.clicked.connect(lambda: self._check_deleted(True))
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.clicked.connect(lambda: self._check_deleted(False))
        self.export_deleted_btn = QPushButton("Recover checked items")
        self.export_deleted_btn.setObjectName("Primary")
        self.export_deleted_btn.clicked.connect(self.export_deleted)
        for btn in (self.scan_deleted_btn, self.select_all_btn, self.clear_btn):
            bb.addWidget(btn)
        bb.addStretch(1)
        bb.addWidget(self.export_deleted_btn)
        lay.addLayout(bb)
        return w

    def _search_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(8)
        intro = muted("Trash, recycle bins, thumbnails and hidden caches – every image is checked against the gallery. ⓘ")
        intro.setToolTip(SEARCH_INTRO)
        lay.addWidget(intro)
        seg = QHBoxLayout()
        seg.setSpacing(6)
        self.search_segments: dict[str, QPushButton] = {}
        self._segment_group = QButtonGroup(w)
        self._segment_group.setExclusive(True)
        for key, label, tip in SEGMENTS:
            b = QPushButton(label)
            b.setObjectName("Segment")
            b.setCheckable(True)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, k=key: self.set_search_filter(k))
            self._segment_group.addButton(b)
            self.search_segments[key] = b
            seg.addWidget(b)
        seg.addStretch(1)
        lay.addLayout(seg)
        self._search_key = "deleted"
        self.search_segments["deleted"].setChecked(True)
        self.search_stack = QStackedWidget()
        self.search_grid = QListWidget()
        self.search_grid.setObjectName("Gallery")
        self.search_grid.setViewMode(QListView.ViewMode.IconMode)
        self.search_grid.setIconSize(QSize(TILE, TILE))
        self.search_grid.setGridSize(QSize(TILE + 22, TILE + 34))
        self.search_grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.search_grid.setMovement(QListView.Movement.Static)
        self.search_grid.setUniformItemSizes(True)
        self.search_grid.setWordWrap(False)
        self.search_grid.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.search_grid.setSpacing(4)
        self.search_grid.itemDoubleClicked.connect(
            lambda it: QDesktopServices.openUrl(QUrl.fromLocalFile(it.data(Qt.ItemDataRole.UserRole))))
        self.search_grid.currentItemChanged.connect(self._show_search_item)
        self.search_empty = QLabel("Click “Search phone” to look for deleted photos.")
        self.search_empty.setObjectName("Muted")
        self.search_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.search_empty.setWordWrap(True)
        self.search_stack.addWidget(self.search_empty)
        self.search_stack.addWidget(self.search_grid)
        lay.addWidget(self.search_stack, 1)
        self.search_detail = RichText("", max_height=58)
        self.search_detail.setVisible(False)
        lay.addWidget(self.search_detail)
        bb = QHBoxLayout()
        self.search_btn = QPushButton("Search phone")
        self.search_btn.setObjectName("Primary")
        self.search_btn.clicked.connect(self.search_photos)
        self.search_lbl = muted("")
        self.open_search_btn = QPushButton("Open results folder")
        self.open_search_btn.clicked.connect(self.open_search_folder)
        bb.addWidget(self.search_btn)
        bb.addWidget(self.search_lbl, 1)
        bb.addWidget(self.open_search_btn)
        lay.addLayout(bb)
        return w

    def _analysis_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(muted(
            "Asks the phone, read-only, how deep recovery can go: whether its raw data partition can be read, how it "
            "is encrypted, whether the bootloader is locked and whether it is rooted. Nothing on the phone is changed."))
        self.analysis_lbl = RichText("Click “Analyze device”.")
        lay.addWidget(self.analysis_lbl, 1)
        bb = QHBoxLayout()
        self.analyze_btn = QPushButton("Analyze device")
        self.analyze_btn.setObjectName("Primary")
        self.analyze_btn.clicked.connect(self.analyze_device)
        bb.addWidget(self.analyze_btn)
        bb.addStretch(1)
        lay.addLayout(bb)
        return w

    # ------------------------------------------------------------------ helpers
    def _selected(self) -> AndroidDevice | None:
        r = self.table.currentRow()
        return self.devices[r] if 0 <= r < len(self.devices) else None

    def _update_buttons(self) -> None:
        busy = self.task is not None
        dev = self._selected()
        ok = dev is not None and dev.state is DeviceState.AUTHORIZED
        self.refresh_btn.setEnabled(not busy)
        self.setup_btn.setEnabled(not busy)
        self.info_btn.setEnabled(ok and not busy)
        self.load_btn.setEnabled(ok and not busy)
        self.export_btn.setEnabled(ok and not busy and self.folders.count() > 0)
        self.scan_deleted_btn.setEnabled(ok and not busy)
        has_items = bool(self.deleted)
        self.select_all_btn.setEnabled(has_items and not busy)
        self.clear_btn.setEnabled(has_items and not busy)
        self.export_deleted_btn.setEnabled(ok and not busy and has_items)
        self.search_btn.setEnabled(ok and not busy)
        self.open_search_btn.setEnabled(self.search_result is not None)
        self.analyze_btn.setEnabled(ok and not busy)
        self.cancel_btn.setEnabled(busy)

    def _selection_changed(self) -> None:
        self.folders.clear()
        self.info = None
        self.show_deleted([], searched=False)
        self.search_result = None
        self._update_segments()
        self._fill_search_grid()
        self.analysis_lbl.setText("Click “Analyze device”.")
        self._update_buttons()

    def _busy(self, task: Task | None) -> None:
        self.task = task
        self.progress.setRange(0, 0 if task else 1)
        self._update_buttons()

    def _error(self, msg: str) -> None:
        self.log.appendPlainText(f"Error: {msg}")
        QMessageBox.warning(self, "Android", msg)

    def _ensure_dest(self) -> Path | None:
        """The folder on this PC where copies from the phone are saved: the chosen one, else Documents\\RecoverX."""
        if self.dest is None:
            default = default_destination()
            try:
                default.mkdir(parents=True, exist_ok=True)
            except OSError:
                self.choose_dest()  # default not writable: let the user pick a folder
                return self.dest
            self._set_dest(default, default=True)
        return self.dest

    def _set_dest(self, folder: Path, *, default: bool = False) -> None:
        self.dest = folder
        self.dest_lbl.setText(f"Save to: {folder}" + ("  (default – change with “Choose destination…”)" if default else ""))

    def _check_deleted(self, on: bool) -> None:
        for i in range(self.deleted_table.rowCount()):
            self.deleted_table.item(i, 0).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def show_deleted(self, items: list[DeletedItem], *, searched: bool = True) -> None:
        self.deleted = items
        rows = []
        for idx, it in enumerate(items):
            chk = item(it.original_name, data=idx)
            chk.setFlags(chk.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            chk.setCheckState(Qt.CheckState.Checked)
            chk.setToolTip(it.remote_path)
            urgent = it.erase_after is not None and it.erase_after - datetime.now().timestamp() < 3 * 86400
            folder = item(it.folder or "/")
            folder.setToolTip(it.remote_path)
            rows.append([chk, item(human_size(it.size), align_right=True),
                         item(erase_text(it), status="incomplete" if urgent else None),
                         item(it.source.label), folder])
        fill_table(self.deleted_table, rows)
        for col, cap in ((0, 230), (2, 190), (3, 130)):  # keep the long folder column from pushing others away
            if self.deleted_table.columnWidth(col) > cap:
                self.deleted_table.setColumnWidth(col, cap)
        self.deleted_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        if not searched:
            self.deleted_lbl.setText("Click “Find deleted items” to search the selected phone.")
        elif not items:
            self.deleted_lbl.setText(NOTHING_DELETED_FOUND)
        else:
            trash = sum(1 for i in items if i.source is DeletedSource.ANDROID_TRASH)
            self.deleted_lbl.setText(
                f"Found {len(items)} item(s), {human_size(sum(i.size for i in items))}: {trash} in Android's trash, "
                f"{len(items) - trash} in app recycle bins. Recover them before Android erases them. " + GALLERY_HINT)
        self._update_buttons()

    @staticmethod
    def _group(it) -> str:
        return "gallery" if it.in_gallery is True else ("deleted" if it.evidence[1] else "unproven")

    def set_search_filter(self, key: str) -> None:
        self._search_key = key
        self.search_segments[key].setChecked(True)
        self._fill_search_grid()

    def _update_segments(self) -> None:
        counts = {"deleted": 0, "unproven": 0, "gallery": 0}
        items = self.search_result.items if self.search_result is not None else []
        for it in items:
            counts[self._group(it)] += 1
        counts["all"] = len(items)
        for key, label, _tip in SEGMENTS:
            self.search_segments[key].setText(f"{label}  {counts[key]}" if self.search_result is not None else label)

    def _fill_search_grid(self) -> None:
        self.search_grid.clear()
        self.search_detail.setVisible(False)
        result = self.search_result
        if result is None:
            self.search_empty.setText("Click “Search phone” to look for deleted photos.")
            self.search_stack.setCurrentWidget(self.search_empty)
            return
        key = self._search_key
        chosen = [it for it in result.items if key == "all" or self._group(it) == key]
        for it in chosen[:MAX_GRID_ITEMS]:
            cell = QListWidgetItem(_tile_icon(it), it.app)
            cell.setData(Qt.ItemDataRole.UserRole, str(it.local_path))
            cell.setData(Qt.ItemDataRole.UserRole + 1, it)
            cell.setToolTip(f"{it.evidence[0]}\nDouble-click to open")
            self.search_grid.addItem(cell)
        if chosen:
            self.search_stack.setCurrentWidget(self.search_grid)
        else:
            self.search_empty.setText(EMPTY_SEGMENT[key])
            self.search_stack.setCurrentWidget(self.search_empty)

    def _show_search_item(self, current, _previous=None) -> None:
        it = current.data(Qt.ItemDataRole.UserRole + 1) if current is not None else None
        if it is None:
            self.search_detail.setVisible(False)
            return
        evidence, status = it.evidence
        color = {"backup_available": "#4caf7d", "partially_recoverable": "#d9b44a"}.get(status or "", "#8b96a8")
        size = f"{it.width}×{it.height} px · " if it.width else ""
        where = it.remote_path + (f" (at 0x{it.offset:X})" if it.offset is not None else "")
        self.search_detail.setText(
            f"<span style='color:{color};font-weight:600'>{escape(evidence)}</span><br>"
            f"<span style='color:#8b96a8'>{size}{human_size(it.size)} · {escape(it.origin.label)} · "
            f"{escape(where)} · gallery check: {escape(it.detail)}</span>")
        self.search_detail.setVisible(True)

    def show_search(self, result) -> None:
        self.search_result = result
        self._update_segments()
        self._fill_search_grid()
        notes = [f"Gallery: {result.gallery_photos:,} photo(s), {result.gallery_videos:,} video(s)"]
        if not result.index_available:
            notes.append("gallery list unreadable – not compared")
        if result.duplicates:
            notes.append(f"{result.duplicates} duplicate(s) skipped")
        if len(result.items) > MAX_GRID_ITEMS:
            notes.append(f"grid shows {MAX_GRID_ITEMS} per view; all files are in the results folder")
        self.search_lbl.setText(" · ".join(notes))
        self.search_lbl.setToolTip("Previews are small copies, not the full-size photos.\n" + str(result.destination))
        self._update_buttons()

    def show_analysis(self, report) -> None:
        facts = "".join(f"<tr><td style='color:#8b96a8;padding-right:12px'>{escape(k)}</td><td>{escape(v)}</td></tr>"
                        for k, v in report.facts.items())
        caps = "".join(
            f"<li><span style='color:{'#3fb27f' if c.available else '#e05d5d'};font-weight:600'>"
            f"{'Possible' if c.available else 'Not possible'}</span> – <b>{escape(c.method)}</b><br>"
            f"<span style='color:#8b96a8'>{escape(c.detail)}</span></li>" for c in report.capabilities)
        notes = "".join(f"<li>{escape(n)}</li>" for n in report.notes)
        self.analysis_lbl.setText(f"<table>{facts}</table><h4>What this phone allows</h4><ul>{caps}</ul>"
                                  f"<h4>Why</h4><ul>{notes}</ul>")

    # ------------------------------------------------------------------ actions
    def refresh(self) -> None:
        loc = self.ctx.android.adb_location()
        self.adb_lbl.setText("ADB: found ✓" if loc else "One step is missing on this computer before a phone can be connected.")
        self.adb_lbl.setToolTip(str(loc) if loc else "")
        self.setup_btn.setVisible(loc is None)

    def show_help(self) -> None:
        """How to connect a phone, and what is left without USB debugging or with a broken screen."""
        dlg = QDialog(self)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.setWindowTitle("Connecting a phone")
        dlg.resize(680, 600)
        lay = QVBoxLayout(dlg)
        lay.addWidget(RichText(HELP_HTML), 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        dlg.open()

    def _ask_setup(self) -> str | None:
        """"download", "file" or None."""
        box = QMessageBox(self)
        box.setWindowTitle("Set up phone connection")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(SETUP_TEXT)
        download = box.addButton("Accept and download", QMessageBox.ButtonRole.AcceptRole)
        file = box.addButton("Use a downloaded ZIP…", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(download)
        box.exec()
        return {download: "download", file: "file"}.get(box.clickedButton())

    def setup_adb(self) -> None:
        if not platform_tools.supported():
            self._error("Install adb with your system's package manager, or set its location in Settings.")
            return
        choice, zip_path = self._ask_setup(), None
        if choice is None:
            return
        if choice == "file":
            name, _ = QFileDialog.getOpenFileName(self, "Platform-Tools ZIP from Google", "", "ZIP files (*.zip)")
            if not name:
                return
            zip_path = Path(name)

        def done(_adb: Path) -> None:
            self.log.appendPlainText("Phone connection is ready. Connect the phone and click Refresh devices.")
            self.refresh()

        self._busy(start_task(lambda p, c: self.ctx.android.setup_adb(zip_path, progress=p, cancel=c), on_result=done,
                              on_progress=self.log.appendPlainText, on_error=self._error,
                              on_cancelled=lambda: self.log.appendPlainText("Set-up cancelled."),
                              on_done=lambda: self._busy(None)))

    def refresh_devices(self) -> None:
        if not self.ctx.android.adb_ready():
            self.setup_adb()
            return

        def done(devs: list[AndroidDevice]) -> None:
            self.devices = devs
            fill_table(self.table, [[item(d.serial), item(d.state.label, status=d.state.value), item(d.model_hint or "-")]
                                    for d in devs])
            self.log.appendPlainText(f"{len(devs)} device(s) detected.")
            if not devs:
                self.log.appendPlainText("No phone found. Click “No USB debugging? Broken screen?” for help.")
            elif len(devs) == 1:
                self.table.selectRow(0)

        self._busy(start_task(lambda p, c: self.ctx.android.list_devices(), on_result=done, on_error=self._error,
                              on_done=lambda: self._busy(None)))

    def read_info(self) -> None:
        case, dev = self.ctx.require_case(self), self._selected()
        if not case or not dev:
            return

        def done(info: DeviceInfo) -> None:
            self.info = info
            self.ctx.android.register_device_source(case.id, info)
            storage = (f"{human_size(info.storage_used_kb * 1024)} used of {human_size(info.storage_total_kb * 1024)}"
                       if info.storage_total_kb else "not reported")
            self.info_lbl.setText(
                f"<b>{info.manufacturer} {info.model}</b><br>Android {info.android_version} (SDK {info.sdk_level}), "
                f"security patch {info.security_patch or '-'}<br>Serial: {info.serial}<br>Shared storage: {storage}")
            self.ctx.data_changed.emit()

        self._busy(start_task(lambda p, c: self.ctx.android.device_info(case.id, dev.serial), on_result=done,
                              on_error=self._error, on_done=lambda: self._busy(None)))

    def load_folders(self) -> None:
        case, dev = self.ctx.require_case(self), self._selected()
        if not case or not dev:
            return

        def done(names: list[str]) -> None:
            self.folders.clear()
            has_media = any(n.casefold() == "android/media" for n in names)
            for n in names:
                path = f"/sdcard/{n}"
                it = QListWidgetItem(path)
                it.setData(Qt.ItemDataRole.UserRole, path)
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Unchecked)
                if n.casefold() == "android":
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                    it.setText(path + ("   (app-private; tick Android/media below)" if has_media else "   (app-private)"))
                    it.setToolTip("Contains app-private areas (Android/data, Android/obb); not exportable as a whole.")
                elif n.casefold() == "android/media":
                    it.setText(path + "   (WhatsApp, Telegram and other app media)")
                    it.setToolTip("Photos, videos and documents that apps such as WhatsApp keep in shared storage.")
                self.folders.addItem(it)
            self._update_buttons()

        self._busy(start_task(lambda p, c: self.ctx.android.shared_folders(case.id, dev.serial), on_result=done,
                              on_error=self._error, on_done=lambda: self._busy(None)))

    def choose_dest(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Where should RecoverX save the files copied from the phone?",
                                             str(self.dest or default_destination().parent))
        if d:
            self._set_dest(Path(d))

    def export(self) -> None:
        case, dev = self.ctx.require_case(self), self._selected()
        if not case or not dev:
            return
        paths = [self.folders.item(i).data(Qt.ItemDataRole.UserRole) or self.folders.item(i).text()
                 for i in range(self.folders.count())
                 if self.folders.item(i).checkState() == Qt.CheckState.Checked]
        if not paths:
            QMessageBox.information(self, "Export", "Tick at least one folder.")
            return
        dest = self._ensure_dest()
        if dest is None:
            return

        def work(progress, cancel):
            return self.ctx.android.export_folders(case.id, dev.serial, paths, dest, case.case_number,
                                                   progress=progress, cancel=cancel)

        def done(result) -> None:
            total = sum(f.size for f in result.files)
            self.log.appendPlainText(f"Done: {len(result.files)} file(s), {human_size(total)} → {result.destination}")
            for e in result.errors:
                self.log.appendPlainText(f"Warning: {e}")
            self.ctx.data_changed.emit()

        self._busy(start_task(work, on_result=done, on_error=self._error, on_progress=self.log.appendPlainText,
                              on_cancelled=lambda: self.log.appendPlainText("Export cancelled; partial files remain in the export folder."),
                              on_done=lambda: self._busy(None)))

    def scan_deleted(self) -> None:
        case, dev = self.ctx.require_case(self), self._selected()
        if not case or not dev:
            return
        self.log.appendPlainText("Searching Android's trash and app recycle bins…")

        def done(items: list[DeletedItem]) -> None:
            self.show_deleted(items)
            self.log.appendPlainText(f"Search finished: {len(items)} deleted item(s) still on the phone.")
            self.ctx.data_changed.emit()

        self._busy(start_task(lambda p, c: self.ctx.android.scan_deleted_items(case.id, dev.serial), on_result=done,
                              on_error=self._error, on_done=lambda: self._busy(None)))

    def export_deleted(self) -> None:
        case, dev = self.ctx.require_case(self), self._selected()
        if not case or not dev:
            return
        chosen = [self.deleted[self.deleted_table.item(i, 0).data(Qt.ItemDataRole.UserRole)]
                  for i in range(self.deleted_table.rowCount())
                  if self.deleted_table.item(i, 0).checkState() == Qt.CheckState.Checked]
        if not chosen:
            QMessageBox.information(self, "Recover", "Tick at least one item.")
            return
        dest = self._ensure_dest()
        if dest is None:
            return

        def work(progress, cancel):
            return self.ctx.android.export_deleted_items(case.id, dev.serial, chosen, dest, case.case_number,
                                                         progress=progress, cancel=cancel)

        def done(result) -> None:
            total = sum(f.size for f in result.files)
            self.log.appendPlainText(f"Recovered {len(result.files)} item(s), {human_size(total)} → {result.destination}")
            for e in result.errors:
                self.log.appendPlainText(f"Warning: {e}")
            self.ctx.data_changed.emit()
            QMessageBox.information(self, "Recover", f"Recovered {len(result.files)} of {len(chosen)} item(s) with their "
                                                     f"original names to:\n{result.destination}")

        self._busy(start_task(work, on_result=done, on_error=self._error, on_progress=self.log.appendPlainText,
                              on_cancelled=lambda: self.log.appendPlainText(
                                  "Recovery cancelled; items copied so far stay in the folder."),
                              on_done=lambda: self._busy(None)))

    def search_photos(self) -> None:
        case, dev = self.ctx.require_case(self), self._selected()
        if not case or not dev:
            return
        dest = self._ensure_dest()
        if dest is None:
            return
        self.log.appendPlainText("Searching for deleted photos (trash, recycle bins, thumbnails, caches)…")

        def work(progress, cancel):
            return self.ctx.android.deleted_photo_search(case.id, dev.serial, dest, case.case_number,
                                                         progress=progress, cancel=cancel)

        def done(result) -> None:
            self.show_search(result)
            self.log.appendPlainText(f"Search finished: {len(result.items)} file(s) kept → {result.destination}")
            for e in result.errors[:20]:
                self.log.appendPlainText(f"Warning: {e}")
            self.ctx.data_changed.emit()

        self._busy(start_task(work, on_result=done, on_error=self._error, on_progress=self.log.appendPlainText,
                              on_cancelled=lambda: self.log.appendPlainText(
                                  "Search cancelled; files saved so far stay in the folder."),
                              on_done=lambda: self._busy(None)))

    def open_search_folder(self) -> None:
        if self.search_result is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.search_result.destination)))

    def analyze_device(self) -> None:
        case, dev = self.ctx.require_case(self), self._selected()
        if not case or not dev:
            return
        self.log.appendPlainText("Probing the phone (read-only): raw read test, encryption, bootloader, root…")

        def done(res) -> None:
            _probe, report = res
            self.show_analysis(report)
            self.log.appendPlainText("Device analysis finished: raw read of userdata - "
                                     + report.facts.get("Raw read of userdata", "?"))
            self.ctx.data_changed.emit()

        self._busy(start_task(lambda p, c: self.ctx.android.device_analysis(case.id, dev.serial), on_result=done,
                              on_error=self._error, on_done=lambda: self._busy(None)))
