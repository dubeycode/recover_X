"""Main window: a short sidebar (the rest is under "More"), a line about the current job, and the page stack."""

from __future__ import annotations

from html import escape

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMainWindow, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from recoverx import __version__
from recoverx.ui.context import AppContext
from recoverx.ui.pages.about import AboutPage, PlannedPage
from recoverx.ui.pages.android import AndroidPage
from recoverx.ui.pages.cases import CasesPage
from recoverx.ui.pages.dashboard import DashboardPage
from recoverx.ui.pages.history import HistoryPage
from recoverx.ui.pages.home import HomePage
from recoverx.ui.pages.reports import ReportsPage
from recoverx.ui.pages.results import ResultsPage
from recoverx.ui.pages.scenarios import ScenariosPage
from recoverx.ui.pages.sd_scan import SdScanPage
from recoverx.ui.pages.settings import SettingsPage
from recoverx.ui.workers import cancel_all_and_wait

MAIN_NAV = (("home", "Home"), ("android", "Phone"), ("sd", "Memory card / USB"), ("results", "Found files"))
MORE_NAV = (("scenarios", "What happened?"), ("cases", "Cases"), ("history", "History"), ("reports", "Reports"),
            ("dashboard", "Overview"), ("settings", "Settings"), ("about", "About"))
HIDDEN_NAV = (("backup", "Backup Analyzer (planned)"),)  # reached from "What happened?" only


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(f"RecoverX {__version__}")
        self.resize(1360, 860)

        self.pages: dict[str, QWidget] = {
            "home": HomePage(ctx),
            "dashboard": DashboardPage(ctx),
            "scenarios": ScenariosPage(ctx),
            "cases": CasesPage(ctx),
            "android": AndroidPage(ctx),
            "sd": SdScanPage(ctx),
            "backup": PlannedPage("Backup Analyzer", "Analysis of documented, owner-provided backup formats is planned "
                                  "for a later milestone, with fixture-based tests for each format."),
            "results": ResultsPage(ctx),
            "history": HistoryPage(ctx),
            "reports": ReportsPage(ctx),
            "settings": SettingsPage(ctx),
            "about": AboutPage(),
        }
        nav_labels = [*MAIN_NAV, *MORE_NAV, *HIDDEN_NAV]

        root = QWidget()
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        side = QWidget()
        side.setObjectName("Sidebar")
        side.setFixedWidth(210)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(0, 0, 0, 12)
        brand = QLabel("RECOVERX")
        brand.setObjectName("Brand")
        sub = QLabel("Get your files back")
        sub.setObjectName("BrandSub")
        sv.addWidget(brand)
        sv.addWidget(sub)
        self.nav = QListWidget()
        self.nav.setObjectName("Nav")
        self._keys: list[str] = []
        for key, label in nav_labels:
            it = QListWidgetItem(label)
            self.nav.addItem(it)
            self._keys.append(key)
        sv.addWidget(self.nav, 1)
        self.more_btn = QPushButton()
        self.more_btn.setObjectName("More")
        self.more_btn.setCheckable(True)
        self.more_btn.toggled.connect(self._show_more)
        sv.addWidget(self.more_btn)
        foot = QLabel("Your files stay on this computer")
        foot.setObjectName("BrandSub")
        sv.addWidget(foot)
        h.addWidget(side)

        main = QWidget()
        mv = QVBoxLayout(main)
        mv.setContentsMargins(0, 0, 0, 0)
        mv.setSpacing(0)
        top = QWidget()
        top.setObjectName("TopBar")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(28, 10, 28, 10)
        self.top = top
        self.case_lbl = QLabel()
        tl.addWidget(self.case_lbl)
        tl.addStretch(1)
        mv.addWidget(top)
        self.stack = QStackedWidget()
        for key, _ in nav_labels:
            self.stack.addWidget(self.pages[key])
        mv.addWidget(self.stack, 1)
        h.addWidget(main, 1)
        self.setCentralWidget(root)

        self.nav.currentRowChanged.connect(self._show)
        ctx.active_case_changed.connect(self._case_changed)
        ctx.navigate.connect(self.go)
        self._show_more(False)
        self._case_changed(None)
        self.nav.setCurrentRow(0)

    def _show_more(self, on: bool) -> None:
        self.more_btn.setText("Less ▴" if on else "More ▾")
        more = {key for key, _ in MORE_NAV}
        hidden = {key for key, _ in HIDDEN_NAV}
        for row, key in enumerate(self._keys):
            self.nav.item(row).setHidden(key in hidden or (key in more and not on))

    def _show(self, row: int) -> None:
        if row < 0:
            return
        if self._keys[row] in dict(MORE_NAV):
            self.more_btn.setChecked(True)  # the menu always shows where the user is
        page = self.pages[self._keys[row]]
        self.stack.setCurrentWidget(page)
        refresh = getattr(page, "refresh", None)
        if refresh:
            refresh()

    def go(self, key: str, arg: object = None) -> None:
        if key == "results" and arg is not None:
            self.pages["results"].show_scan(arg)  # type: ignore[attr-defined]
        android_tabs = {"current": 0, "deleted": 1, "previews": 2, "search": 2, "personal": 3, "analysis": 4}
        if key == "android" and arg in android_tabs:
            self.pages["android"].tabs.setCurrentIndex(android_tabs[arg])  # type: ignore[attr-defined]
        row = self._keys.index(key)
        if self.nav.currentRow() == row:
            self._show(row)
        else:
            self.nav.setCurrentRow(row)
        if key == "android" and arg == "help":
            self.pages["android"].show_help()  # type: ignore[attr-defined]

    def _case_changed(self, case) -> None:
        self.top.setVisible(case is not None)
        if case is not None:
            closed = "" if case.is_authorized else " &nbsp;·&nbsp; <span style='color:#e05d5d'>closed</span>"
            device = f" &nbsp;·&nbsp; {escape(case.device_reference)}" if case.device_reference else ""
            self.case_lbl.setText(f"<span style='color:#8b96a8'>Working on:</span> <b>{escape(case.customer_reference)}</b>"
                                  f"{device}{closed}")
            self.case_lbl.setToolTip(f"Case {case.case_number}\nAllowed by: {case.authorized_by or '-'}\n"
                                     f"Scope: {case.authorization_scope or '-'}")
        current = self.stack.currentWidget()
        if current is not None and hasattr(current, "refresh"):
            current.refresh()

    def closeEvent(self, event: QCloseEvent) -> None:
        cancel_all_and_wait()
        self.ctx.android.discard_photo_search()  # finds the user did not save are not kept
        super().closeEvent(event)
