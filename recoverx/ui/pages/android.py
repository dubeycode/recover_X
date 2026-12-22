"""Android Devices: detection, device info, shared-storage folder export, recently deleted items, deleted-photo search
(compared with the gallery) and Device Analysis (read-only probes of how deep recovery can go)."""

from __future__ import annotations

from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QListView, QListWidget, QListWidgetItem, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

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
        super().__init__("Android Devices", "Detect devices with authorized USB debugging, copy shared-storage folders, "
                                            "recover recently deleted items still kept in a trash, search for "
                                            "deleted photos, and analyse what the phone allows.")
        self.ctx = ctx
        self.devices: list[AndroidDevice] = []
        self.info: DeviceInfo | None = None
        self.task: Task | None = None
        self.deleted: list[DeletedItem] = []
        self.search_result = None

        a = assess_android_adb()
        self.body.addWidget(Banner("<b>What this can and cannot do.</b> " + " ".join(a.reasons)))

        row = QHBoxLayout()
        left = Card("Connected devices")
        self.adb_lbl = muted("")
        left.layout_.addWidget(self.adb_lbl)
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
        row.addWidget(left, 2)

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
        right.layout_.addWidget(self.progress)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFixedHeight(80)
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
        lay.addWidget(muted(SEARCH_INTRO))
        fl = QHBoxLayout()
        fl.addWidget(QLabel("Show:"))
        self.search_filter = QComboBox()
        for label, key in (("Deleted (with evidence)", "deleted"), ("Not in gallery (no proof of deletion)", "unproven"),
                           ("Still in gallery (existing photos)", "gallery"), ("Everything found", "all")):
            self.search_filter.addItem(label, key)
        self.search_filter.currentIndexChanged.connect(self._fill_search_grid)
        fl.addWidget(self.search_filter, 1)
        lay.addLayout(fl)
        self.search_grid = QListWidget()
        self.search_grid.setViewMode(QListView.ViewMode.IconMode)
        self.search_grid.setIconSize(QSize(96, 96))
        self.search_grid.setGridSize(QSize(118, 132))
        self.search_grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.search_grid.setMovement(QListView.Movement.Static)
        self.search_grid.setWordWrap(True)
        self.search_grid.setMinimumHeight(180)
        self.search_grid.itemDoubleClicked.connect(
            lambda it: QDesktopServices.openUrl(QUrl.fromLocalFile(it.data(Qt.ItemDataRole.UserRole))))
        lay.addWidget(self.search_grid, 1)
        self.search_lbl = muted("Click “Search phone”. Previews of photos that are still in the gallery are kept apart.")
        lay.addWidget(self.search_lbl)
        bb = QHBoxLayout()
        self.search_btn = QPushButton("Search phone")
        self.search_btn.setObjectName("Primary")
        self.search_btn.clicked.connect(self.search_photos)
        self.open_search_btn = QPushButton("Open results folder")
        self.open_search_btn.clicked.connect(self.open_search_folder)
        bb.addWidget(self.search_btn)
        bb.addStretch(1)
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
        self.search_grid.clear()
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

    def _fill_search_grid(self) -> None:
        self.search_grid.clear()
        result = self.search_result
        if result is None:
            return
        key = self.search_filter.currentData()
        shown = 0
        for it in result.items:
            evidence, status = it.evidence
            group = "gallery" if it.in_gallery is True else ("deleted" if status else "unproven")
            if key != "all" and group != key:
                continue
            if shown >= MAX_GRID_ITEMS:
                break
            pix = QPixmap(str(it.local_path)) if it.kind == "photo" else QPixmap()
            icon = QIcon(pix.scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio,
                                    Qt.TransformationMode.SmoothTransformation)) if not pix.isNull() else QIcon()
            caption = it.app if not pix.isNull() else f"{it.app}\n{it.file_type.upper()}"
            cell = QListWidgetItem(icon, caption)
            cell.setData(Qt.ItemDataRole.UserRole, str(it.local_path))
            size = f"{it.width}×{it.height} px · " if it.width else ""
            cell.setToolTip(f"{evidence}\n{size}{human_size(it.size)} · {it.origin.label}\n"
                            f"Phone: {it.remote_path}" + (f" at 0x{it.offset:X}" if it.offset is not None else "")
                            + f"\nGallery check: {it.detail}\nDouble-click to open")
            self.search_grid.addItem(cell)
            shown += 1

    def show_search(self, result) -> None:
        self.search_result = result
        groups = {"deleted": 0, "unproven": 0, "gallery": 0}
        for it in result.items:
            groups["gallery" if it.in_gallery is True else ("deleted" if it.evidence[1] else "unproven")] += 1
        self._fill_search_grid()
        parts = [f"<b>{groups['deleted']} deleted</b> (trash copies and previews whose photo is gone)",
                 f"{groups['unproven']} not in the gallery without proof of deletion",
                 f"{groups['gallery']} copies of photos still in the gallery (hidden by default)"]
        extra = []
        if not result.index_available:
            extra.append("The gallery list could not be read, so previews could not be checked against it.")
        if result.duplicates:
            extra.append(f"{result.duplicates} duplicate(s) skipped.")
        if len(result.items) > MAX_GRID_ITEMS:
            extra.append(f"The grid shows up to {MAX_GRID_ITEMS}; every file is in the results folder.")
        self.search_lbl.setText(
            f"Gallery: {result.gallery_photos} photo(s), {result.gallery_videos} video(s). Found: " + "; ".join(parts)
            + ". Previews are small copies, not the full-size photos. " + " ".join(extra))
        self.search_lbl.setToolTip(str(result.destination))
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
        self.adb_lbl.setText(f"ADB: {loc}" if loc else "ADB not found - install Android SDK Platform-Tools or set the path in Settings.")

    def refresh_devices(self) -> None:
        def done(devs: list[AndroidDevice]) -> None:
            self.devices = devs
            fill_table(self.table, [[item(d.serial), item(d.state.label, status=d.state.value), item(d.model_hint or "-")]
                                    for d in devs])
            self.log.appendPlainText(f"{len(devs)} device(s) detected.")
            if not devs:
                self.log.appendPlainText("No device: enable USB debugging, connect the cable and accept the prompt on the phone.")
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
