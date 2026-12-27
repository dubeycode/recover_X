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
    assert banner.isVisibleTo(win) and "No memory card scans" in banner.label.text()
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


def test_android_search_shows_one_type_at_a_time(app, data_dir, tmp_path, monkeypatch):
    from test_photo_search import OTHER_TYPES, FakePhone

    from recoverx.adb.adb_client import AdbClient
    from recoverx.ui.context import AppContext
    from recoverx.ui.main_window import MainWindow
    from recoverx.ui.pages import android as android_page

    monkeypatch.setattr(android_page.QMessageBox, "warning", lambda *a: pytest.fail(a[2]))
    phone = FakePhone()
    phone.files.update({path: content for path, (content, _) in OTHER_TYPES.items()})
    ctx = AppContext(AppConfig.load())
    ctx.android._client = AdbClient(runner=phone)
    win = MainWindow(ctx)
    ctx.set_active_case(ctx.cases.create_case(customer_reference="Phone", device_reference="Infinix",
                                              authorized_by="Owner", authorization_scope="own phone",
                                              owner_authorization_confirmed=True))
    win.go("android", "search")
    page = win.pages["android"]
    assert page.type_list.isHidden()  # nothing to sort before the search
    page.refresh_devices()
    _wait(app, page)
    page.search_photos()
    _wait(app, page)

    def shown() -> list[str]:
        return [page.search_grid.item(i).text() for i in range(page.search_grid.count())]

    def types() -> dict[str, int]:
        rows = [page.type_list.item(i) for i in range(page.type_list.count())]
        return {r.text().rsplit(None, 1)[0]: int(r.text().split()[-1]) for r in rows if not r.isHidden()}

    assert not page.type_list.isHidden()
    page.set_search_filter("unproven")
    assert types() == {"Photos": 1, "Videos": 1, "Audio": 1, "Documents (PDF)": 1, "Contacts": 1, "All types": 5}
    assert shown() == ["WA status"]  # photos only, not mixed with the video and the PDF
    page.type_list.setCurrentRow(3)  # as a click does
    assert len(shown()) == 1 and shown()[0].startswith("bill.pdf") and "1 file" in page.save_search_btn.text()
    page.set_search_type("all")
    assert len(shown()) == 5 and "5 file" in page.save_search_btn.text()
    page.set_search_type("video")
    page.set_search_filter("deleted")  # no deleted videos: goes to the first type that has files
    assert page._search_type == "photo" and types()["Other files"] == 1 and len(shown()) == 2
    page.set_search_type("contact")
    assert "Contacts & messages" in page.search_empty.text() and page.save_search_btn.isHidden()
    win.close()


def test_android_photo_search_and_device_analysis_tabs(app, data_dir, out, monkeypatch):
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
    assert page.tabs.currentIndex() == 2 and page.tabs.tabText(3) == "Contacts && messages"
    assert page.tabs.tabText(4) == "Phone check"
    page.refresh_devices()
    _wait(app, page)
    assert page.search_btn.isEnabled() and page.analyze_btn.isEnabled()
    page.dest = out
    page.search_photos()
    _wait(app, page)
    assert not warnings, warnings
    assert not list(out.iterdir()) and "Not saved yet" in page.search_lbl.text()  # searching saves nothing
    assert not page.save_search_btn.isHidden() and page.open_search_btn.isHidden()
    assert page.search_grid.count() == 2  # trash copy + preview of a deleted photo; gallery copies hidden
    assert page.search_segments["deleted"].text().split() == ["Deleted", "2"]
    assert page.search_segments["unproven"].text().endswith("1") and "Gallery: 1 photo" in page.search_lbl.text()
    page.search_grid.setCurrentRow(0)
    assert page.search_detail.isVisible() is False or "Deleted" in page.search_detail.text()
    page.set_search_filter("gallery")
    assert page.search_grid.count() == 1
    page.set_search_filter("deleted")
    assert "2" in page.save_search_btn.text()
    page.save_search()
    _wait(app, page)
    assert not warnings, warnings
    assert len([p for p in out.rglob("*") if p.is_file()]) == 3  # the two shown files and manifest.csv
    assert not page.open_search_btn.isHidden()
    page.analyze_device()
    _wait(app, page)
    assert "Permission denied" in page.analysis_lbl.text() and "Not possible" in page.analysis_lbl.text()
    win.go("results")
    assert "Deleted photos (with evidence)" in win.pages["results"].empty_banner.label.text()
    assert list(ctx.config.temp_dir.iterdir())
    win.close()
    assert not list(ctx.config.temp_dir.iterdir()) and list(out.iterdir())


def test_android_personal_data_backup_tab(app, data_dir, out, monkeypatch):
    """Contacts & messages tab reads the content providers and writes a .vcf and .csv files."""
    from test_personal_data import FakePhone

    from recoverx.adb.adb_client import AdbClient
    from recoverx.ui.context import AppContext
    from recoverx.ui.main_window import MainWindow
    from recoverx.ui.pages import android as android_page

    warnings: list[str] = []
    monkeypatch.setattr(android_page.QMessageBox, "warning", lambda *a: warnings.append(a[2]))
    ctx = AppContext(AppConfig.load())
    ctx.android._client = AdbClient(runner=FakePhone())
    win = MainWindow(ctx)
    ctx.set_active_case(ctx.cases.create_case(customer_reference="Phone", device_reference="Pixel",
                                              authorized_by="Owner", authorization_scope="own phone",
                                              owner_authorization_confirmed=True))
    win.go("android", "personal")
    page = win.pages["android"]
    assert page.tabs.tabText(page.tabs.currentIndex()) == "Contacts && messages"
    page.refresh_devices()
    _wait(app, page)
    assert page.backup_personal_btn.isEnabled()
    page.dest = out
    page.backup_personal()
    _wait(app, page)
    assert not warnings, warnings
    saved = sorted(p.name for p in page._personal_folder.iterdir())
    assert saved == ["call_log.csv", "contacts.vcf", "manifest.csv", "messages.csv"]
    assert "Contacts:" in page.personal_lbl.text()
    assert not page.open_personal_btn.isHidden()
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
    assert "Lost Photo.jpg" in results.detail.text() and "SHA-256" not in results.detail.text()  # short by default
    assert results.table.isColumnHidden(1)
    results.details_btn.setChecked(True)
    assert not results.table.isColumnHidden(1)
    assert "Unallocated" in results.detail.text() and "SHA-256" in results.detail.text()
    win.close()


def test_found_files_are_saved_in_their_original_folders(app, data_dir, tmp_path, out, make, monkeypatch):
    from tools.rx_images import FatImage

    from recoverx.ui.context import AppContext
    from recoverx.ui.main_window import MainWindow
    from recoverx.ui.pages import results as module

    ctx = AppContext(AppConfig.load())
    ctx.config.allow_same_volume_export = True
    win = MainWindow(ctx)
    case = ctx.cases.create_case(customer_reference="UI", device_reference="card", authorized_by="Owner",
                                 authorization_scope="photos", owner_authorization_confirmed=True)
    ctx.set_active_case(case)
    photo = make["png"]()
    img = FatImage(size=8 << 20, fat_bits=16)
    img.mkdir("/DCIM")
    img.add_file("/DCIM/Lost Photo.png", photo)
    img.delete("/DCIM/Lost Photo.png")
    src = ctx.scans.register_image_source(case.id, img.save(tmp_path / "card.img"))
    win.go("results", ctx.recovery.quick_scan(case.id, src.id).scan_id)
    page = win.pages["results"]
    messages: list[str] = []
    monkeypatch.setattr(module.QFileDialog, "getExistingDirectory", lambda *a, **k: str(out))
    for kind in ("information", "warning"):
        monkeypatch.setattr(module.QMessageBox, kind, lambda *a: messages.append(a[-1]))

    def save() -> list[str]:
        before = set(out.rglob("*.png"))
        page.select_validated()
        page.export()
        _wait(app, page)
        new = set(out.rglob("*.png")) - before
        assert all(p.read_bytes() == photo for p in new)
        return [p.relative_to(out).as_posix().split("/", 1)[1] for p in new]

    assert page.folders_chk.isChecked()  # on unless the user switches it off
    assert save() == ["recoverable/DCIM/Lost Photo.png"], messages
    page.folders_chk.setChecked(False)
    assert save() == ["recoverable/Lost Photo.png"], messages
    assert all(m.startswith("Saved 1 file(s)") for m in messages)
    win.close()


def test_menu_is_short_and_home_opens_each_task(app, data_dir):
    from recoverx.ui.context import AppContext
    from recoverx.ui.main_window import MainWindow

    win = MainWindow(AppContext(AppConfig.load()))
    home = win.pages["home"]
    assert win.stack.currentWidget() is home

    def menu():
        return [win.nav.item(i).text() for i in range(win.nav.count()) if not win.nav.item(i).isHidden()]

    assert menu() == ["Home", "Phone", "Memory card / USB", "Found files"]
    for key, page, tab in (("copy", "android", 0), ("deleted", "android", 1), ("photos", "android", 2), ("card", "sd", None)):
        home.cards[key].clicked.emit()
        assert win.stack.currentWidget() is win.pages[page]
        assert tab is None or win.pages["android"].tabs.currentIndex() == tab
    win.go("settings")  # opening a page from "More" shows where it is in the menu
    assert "Settings" in menu() and not any("planned" in m for m in menu())
    win.more_btn.setChecked(False)
    assert len(menu()) == 4
    assert not win.top.isVisibleTo(win)  # no line about a job before there is one
    win.close()


def test_one_question_replaces_the_case_form(app, data_dir, monkeypatch):
    """No case yet: the user must state that the examination is allowed; cancelling creates nothing."""
    from recoverx.ui import context as context_module
    from recoverx.ui.context import AppContext
    from recoverx.ui.main_window import MainWindow
    from recoverx.ui.permission import PermissionDialog

    dlg = PermissionDialog(None, "Asha")
    assert not dlg.start_btn.isEnabled()  # nothing is chosen in advance
    dlg.other.setChecked(True)
    assert not dlg.start_btn.isEnabled()  # the owner's name is missing
    dlg.owner.setText("  Ravi ")
    assert dlg.start_btn.isEnabled() and dlg.case_fields()["authorized_by"] == "Ravi"
    dlg.mine.setChecked(True)
    fields = dlg.case_fields()
    assert fields["authorized_by"] == "Asha" and fields["owner_authorization_confirmed"]

    ctx = AppContext(AppConfig.load())
    win = MainWindow(ctx)
    answers = [None, fields]
    monkeypatch.setattr(context_module, "ask_permission", lambda *_: answers.pop(0))
    assert ctx.require_case(win) is None and ctx.cases.list_cases() == []
    case = ctx.require_case(win)
    assert case.is_authorized and ctx.active_case.id == case.id
    assert ctx.require_case(win).id == case.id and not answers  # asked once
    assert "authorization_recorded" in [a["action"] for a in ctx.cases.audit_trail(case.id)]
    assert win.top.isVisibleTo(win) and "My own device" in win.case_lbl.text()
    win.close()

    ctx = AppContext(AppConfig.load())  # the next start offers that session again
    win = MainWindow(ctx)
    home = win.pages["home"]
    assert home.continue_btn.isVisibleTo(win) and "My own device" in home.continue_btn.text()
    home.continue_btn.click()
    assert ctx.active_case.id == case.id and win.stack.currentWidget() is win.pages["results"]
    win.close()


def test_phone_page_says_what_to_do_next(app, data_dir, monkeypatch):
    from recoverx.adb.device_manager import AndroidDevice, DeviceState
    from recoverx.ui.context import AppContext
    from recoverx.ui.main_window import MainWindow

    ctx = AppContext(AppConfig.load())
    found: list[AndroidDevice] = []
    monkeypatch.setattr(ctx.android, "adb_ready", lambda: True)
    monkeypatch.setattr(ctx.android, "list_devices", lambda: list(found))
    win = MainWindow(ctx)
    win.go("android")
    page = win.pages["android"]
    assert page.task is None  # the automatic search needs a visible window
    assert "No phone found" in page.state_lbl.text() and not page.scan_deleted_btn.isEnabled()

    def search(*devices):
        found[:] = devices
        page.refresh_devices()
        _wait(app, page)

    one = AndroidDevice("A1", DeviceState.UNAUTHORIZED, "unauthorized", {})
    search(one)
    assert "tap <b>Allow</b>" in page.state_lbl.text() and not page.scan_deleted_btn.isEnabled()
    ready = AndroidDevice("A1", DeviceState.AUTHORIZED, "device", {"model": "Infinix_X675"})
    search(ready)
    assert "Infinix X675</b> is connected" in page.state_lbl.text() and page.scan_deleted_btn.isEnabled()
    assert not page.device_combo.isVisibleTo(win) and not page.export_deleted_btn.isVisibleTo(win)
    monkeypatch.setattr(ctx.android, "shared_folders", lambda *_: ["Android", "DCIM"])
    ctx.set_active_case(ctx.cases.create_case(customer_reference="Me", device_reference="", authorized_by="Me",
                                              authorization_scope="own phone", owner_authorization_confirmed=True))
    assert not page.folders.isVisibleTo(win)
    page.load_folders()
    _wait(app, page)
    page.tabs.setCurrentIndex(0)
    assert page.folders.isVisibleTo(win) and page.export_btn.isVisibleTo(win) and page.export_btn.isEnabled()
    second = AndroidDevice("B2", DeviceState.AUTHORIZED, "device", {})
    search(second, ready)
    assert page._selected() is ready and page.folders.count() == 2  # the same phone stays chosen
    assert page.device_combo.isVisibleTo(win)
    page.device_combo.setCurrentIndex(0)
    assert page._selected() is second and page.folders.count() == 0  # never the other phone's list
    search()
    assert page._selected() is None and "No phone found" in page.state_lbl.text()
    win.close()


def test_memory_card_page_shows_technical_parts_only_on_request(app, data_dir):
    from recoverx.ui.context import AppContext
    from recoverx.ui.main_window import MainWindow

    win = MainWindow(AppContext(AppConfig.load()))
    win.go("sd")
    page = win.pages["sd"]
    for w in (page.advanced, page.progress, page.pause_btn, page.cancel_btn, page.results_btn, page.live_card):
        assert not w.isVisibleTo(win)
    assert page.live.isColumnHidden(5)
    page.advanced_btn.setChecked(True)
    assert page.advanced.isVisibleTo(win) and not page.live.isColumnHidden(5)
    win.close()


def test_phone_page_looks_for_a_phone_once_when_it_is_shown(app, data_dir, monkeypatch):
    from recoverx.ui.context import AppContext
    from recoverx.ui.main_window import MainWindow

    ctx, calls = AppContext(AppConfig.load()), []
    monkeypatch.setattr(ctx.android, "adb_ready", lambda: True)
    monkeypatch.setattr(ctx.android, "list_devices", lambda: calls.append(1) or [])
    win = MainWindow(ctx)
    win.show()
    for _ in range(2):
        win.go("android")
        _wait(app, win.pages["android"])
        win.go("home")
    assert calls == [1]
    win.close()
