"""Headless UI smoke test: pages render real data without errors."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from recoverx.core.config import AppConfig  # noqa: E402
from recoverx.engines.carving.types import FileType  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_pages_show_scan_results(app, data_dir, tmp_path, make):
    from recoverx.ui.context import AppContext
    from recoverx.ui.main_window import MainWindow
    from recoverx.validation.image_validator import render_thumbnail

    ctx = AppContext(AppConfig.load())
    win = MainWindow(ctx)
    case = ctx.cases.create_case(customer_reference="UI", device_reference="card", authorized_by="Owner",
                                 authorization_scope="photos", owner_authorization_confirmed=True)
    ctx.set_active_case(case)
    img = tmp_path / "img" / "card.img"
    img.parent.mkdir()
    img.write_bytes(b"\x00" * 2048 + make["png"]() + b"\x00" * 2048 + make["jpeg"]())
    src = ctx.scans.register_image_source(case.id, img)
    scan = ctx.scans.run_carve_scan(case.id, src.id, tuple(FileType))

    win.go("sd")
    assert "SHA-256" in win.pages["sd"].src_info.text()
    win.go("results", scan.scan_id)
    results = win.pages["results"]
    assert results.table.rowCount() == 2
    results.select_validated()
    assert all(results.table.item(i, 0).checkState().value == 2 for i in range(2))
    win.go("history")
    assert win.pages["history"].scans.rowCount() == 1
    win.go("dashboard")
    assert win.pages["dashboard"].cards["validated"].value.text() == "2"
    assert render_thumbnail(make["png"]())[:8] == b"\x89PNG\r\n\x1a\n"
    win.close()


def _wait(app, page) -> None:
    """Let a page's background task finish and deliver its queued signals."""
    from PySide6.QtCore import QThreadPool

    for _ in range(100):
        QThreadPool.globalInstance().waitForDone(2000)
        app.processEvents()
        if page.task is None:
            return
    raise AssertionError("background task did not finish")


def test_android_recently_deleted_flow_and_results_explanation(app, data_dir, tmp_path, monkeypatch):
    """Click path of the Recently deleted tab with a simulated phone, then the Results page for a phone-only case."""
    from test_deleted_items import FakePhone

    from recoverx.adb.adb_client import AdbClient
    from recoverx.ui.context import AppContext
    from recoverx.ui.main_window import MainWindow
    from recoverx.ui.pages import android as android_page

    shown: list[str] = []
    monkeypatch.setattr(android_page.QMessageBox, "information", lambda *a: shown.append(a[2]))
    monkeypatch.setattr(android_page.QMessageBox, "warning", lambda *a: shown.append("WARNING " + a[2]))

    ctx = AppContext(AppConfig.load())
    ctx.android._client = AdbClient(runner=FakePhone())
    win = MainWindow(ctx)
    case = ctx.cases.create_case(customer_reference="Phone", device_reference="Infinix", authorized_by="Owner",
                                 authorization_scope="recently deleted", owner_authorization_confirmed=True)
    ctx.set_active_case(case)

    win.go("results")
    banner = win.pages["results"].empty_banner
    assert banner.isVisibleTo(win) and "No SD card scans" in banner.label.text()
    assert "Nothing has been copied from a phone" in banner.label.text()
    assert not win.pages["results"].export_btn.isEnabled()

    win.go("android")
    page = win.pages["android"]
    page.refresh_devices()
    _wait(app, page)
    assert page._selected() is not None  # the only device is selected automatically
    assert page.scan_deleted_btn.isEnabled()
    page.scan_deleted()
    _wait(app, page)
    assert len(page.deleted) == 6 and page.export_deleted_btn.isEnabled()
    page.dest = tmp_path
    page.export_deleted()
    _wait(app, page)
    assert not [m for m in shown if m.startswith("WARNING")], shown
    assert shown and shown[-1].startswith("Recovered 6 of 6 item(s)")
    out = next(tmp_path.glob("RecoverX_*_deleted_*"))
    assert (out / "android_trash" / "Download" / "Receipt 2026.pdf").is_file()

    win.go("results")
    text = win.pages["results"].empty_banner.label.text()
    assert "Recovered deleted items: 6 file(s)" in text and out.name in text
    win.close()


def test_scenario_page_routes_to_the_right_screen(app, data_dir):
    """Every loss scenario has an outlook and honest text; its buttons open the matching screen and tab."""
    from recoverx.ui.context import AppContext
    from recoverx.ui.main_window import MainWindow
    from recoverx.ui.pages.scenarios import SCENARIOS

    win = MainWindow(AppContext(AppConfig.load()))
    win.go("scenarios")
    page = win.pages["scenarios"]
    assert len(page.tiles) == len(SCENARIOS) == 12
    for s in SCENARIOS:
        assert s.summary and s.cannot, s.key  # every situation says what is not possible
        assert all("%" not in t for t in (s.summary, *s.can, *s.cannot, *s.now)), s.key  # no percentages
        page.select(s.key)
        assert page.detail.title.text() == s.title
        assert s.outlook.label in page.detail.chip.text()
        assert [b.text() for b in page.detail.route_btns] == [r.label for r in s.routes]

    page.select("accidental_deletion")
    page.detail.route_btns[0].click()  # Recently deleted
    assert win.stack.currentWidget() is win.pages["android"]
    assert win.pages["android"].tabs.currentIndex() == 1
    win.go("scenarios")
    page.select("sd_card")
    page.detail.route_btns[0].click()
    assert win.stack.currentWidget() is win.pages["sd"]
    win.close()


def test_dialogs_are_readable_with_a_light_windows_theme(app):
    from PySide6.QtGui import QColor, QPalette

    from recoverx.ui.theme import STYLESHEET

    light = QPalette(QColor("#f0f0f0"))
    for dialog in (QtWidgets.QMessageBox(), QtWidgets.QDialog()):
        dialog.setPalette(light)
        dialog.setStyleSheet(STYLESHEET)
        dialog.resize(200, 100)
        assert dialog.grab().toImage().pixelColor(3, 3).lightness() < 80


def test_phone_connection_is_set_up_from_the_android_page(app, data_dir, monkeypatch):
    """A computer without adb: the page offers the set-up instead of an error, and finds adb afterwards."""
    from recoverx.adb import platform_tools
    from recoverx.ui.context import AppContext
    from recoverx.ui.main_window import MainWindow
    from recoverx.ui.pages import android as android_page

    installed = []

    def install(folder, zip_path, *, progress, cancel):
        progress("Downloading from Google… 50 %")
        installed.append(folder)
        return platform_tools.installed_adb(folder)

    monkeypatch.setattr(platform_tools, "install", install)
    monkeypatch.setattr(platform_tools, "supported", lambda: True)
    monkeypatch.setattr("recoverx.services.android_service.locate_adb", lambda _c, d: d / "adb.exe" if installed else None)
    monkeypatch.setattr(android_page.QMessageBox, "warning", lambda *a: pytest.fail(a[2]))
    answers = [None, "download"]
    monkeypatch.setattr(android_page.AndroidPage, "_ask_setup", lambda _self: answers.pop(0))

    ctx = AppContext(AppConfig.load())
    win = MainWindow(ctx)
    win.go("android")
    page = win.pages["android"]
    assert page.setup_btn.isVisibleTo(win)
    page.refresh_devices()  # declined
    assert page.task is None and not installed
    page.refresh_devices()
    _wait(app, page)
    assert installed == [ctx.config.data_dir]
    assert not page.setup_btn.isVisibleTo(win) and "ready" in page.status_lbl.text()

    win.go("scenarios")
    win.pages["scenarios"].select("broken_screen")
    win.pages["scenarios"].detail.route_btns[0].click()
    dialogs = page.findChildren(android_page.QDialog)
    assert win.stack.currentWidget() is page and len(dialogs) == 1
    dialogs[0].reject()
    win.close()


def test_android_photo_search_and_device_analysis_tabs(app, data_dir, tmp_path, monkeypatch):
    """Deleted-photo search hides gallery copies by default; Device analysis shows the phone's raw-read answer."""
    from test_photo_search import FakePhone

    from recoverx.adb.adb_client import AdbClient
    from recoverx.ui.context import AppContext
    from recoverx.ui.main_window import MainWindow
    from recoverx.ui.pages import android as android_page

    warnings: list[str] = []
    monkeypatch.setattr(android_page.QMessageBox, "warning", lambda *a: warnings.append(a[2]))
    ctx = AppContext(AppConfig.load())
    ctx.android._client = AdbClient(runner=FakePhone())
    win = MainWindow(ctx)
    ctx.set_active_case(ctx.cases.create_case(customer_reference="Phone", device_reference="Infinix",
                                              authorized_by="Owner", authorization_scope="own phone",
                                              owner_authorization_confirmed=True))
    win.go("android", "search")
    page = win.pages["android"]
    assert page.tabs.currentIndex() == 2 and page.tabs.tabText(3) == "Device analysis"
    page.refresh_devices()
    _wait(app, page)
    assert page.search_btn.isEnabled() and page.analyze_btn.isEnabled()
    page.dest = tmp_path
    page.search_photos()
    _wait(app, page)
    assert not warnings, warnings
    assert page.search_grid.count() == 2  # trash copy + preview of a deleted photo; gallery copies hidden
    assert page.search_segments["deleted"].text().split() == ["Deleted", "2"]
    assert page.search_segments["unproven"].text().endswith("1") and "Gallery: 1 photo" in page.search_lbl.text()
    page.search_grid.setCurrentRow(0)
    assert page.search_detail.isVisible() is False or "Deleted" in page.search_detail.text()
    page.set_search_filter("gallery")
    assert page.search_grid.count() == 1
    page.analyze_device()
    _wait(app, page)
    assert "Permission denied" in page.analysis_lbl.text() and "Not possible" in page.analysis_lbl.text()
    win.go("results")
    assert "Deleted photo search" in win.pages["results"].empty_banner.label.text()
    win.close()


def test_sd_page_quick_and_deep_scan_with_core_engine(app, data_dir, tmp_path, make):
    from tools.rx_images import FatImage

    from recoverx.ui.context import AppContext
    from recoverx.ui.main_window import MainWindow

    ctx = AppContext(AppConfig.load())
    win = MainWindow(ctx)
    case = ctx.cases.create_case(customer_reference="UI", device_reference="card", authorized_by="Owner",
                                 authorization_scope="photos", owner_authorization_confirmed=True)
    ctx.set_active_case(case)
    img = FatImage()
    img.add_file("/Kept Photo.jpg", make["jpeg"](seed=1))
    img.add_file("/Lost Photo.jpg", make["jpeg"](seed=2))
    img.delete("/Lost Photo.jpg")
    (tmp_path / "img").mkdir()
    path = img.save(tmp_path / "img" / "card.img", mbr=True)
    ctx.scans.register_image_source(case.id, path)
    win.go("sd")
    page = win.pages["sd"]
    page.device_analysis()
    _wait(app, page)
    assert "FAT32" in page.analysis_lbl.text() and "Quick Scan" in page.analysis_lbl.text()
    page.start_scan("quick")
    _wait(app, page)
    assert page.live.rowCount() == 1 and page.live.item(0, 1).text() == "Lost Photo.jpg"
    assert page.live.item(0, 6).text() == "Recoverable"
    page.start_scan("deep")
    _wait(app, page)
    assert page.live.rowCount() == 1 and page.live.item(0, 4).text() == "File carving in unallocated space"
    win.go("results", page.last_scan_id)
    results = win.pages["results"]
    assert results.table.rowCount() == 1 and results.table.item(0, 2).text() == "Lost Photo.jpg"
    results.select_validated()
    assert results.table.item(0, 0).checkState().value == 2
    results.table.selectRow(0)
    assert "Unallocated" in results.detail.text() and "SHA-256" in results.detail.text()
    win.close()
