"""Shared application state handed to every page."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMessageBox, QWidget

from recoverx.core.config import AppConfig
from recoverx.database.repository import Repository
from recoverx.services.android_service import AndroidService
from recoverx.services.case_service import Case, CaseService
from recoverx.services.export_service import ExportService
from recoverx.services.recovery_service import RecoveryService
from recoverx.services.report_service import ReportService
from recoverx.services.scan_service import ScanService
from recoverx.ui.permission import ask_permission


class AppContext(QObject):
    active_case_changed = Signal(object)  # Case | None
    data_changed = Signal()
    navigate = Signal(str, object)  # page key, optional argument

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self.config = config
        self.repo = Repository(config.db_path)
        self.cases = CaseService(self.repo, config.operator_name)
        self.scans = ScanService(self.repo, config)
        self.exports = ExportService(self.repo, config)
        self.recovery = RecoveryService(self.repo, config, self.scans)
        self.android = AndroidService(self.repo, config, self.exports)
        self.reports = ReportService(self.repo, config)
        self.active_case: Case | None = None

    def set_active_case(self, case: Case | None) -> None:
        self.active_case = case
        self.active_case_changed.emit(case)

    def reload_active_case(self) -> None:
        if self.active_case:
            self.set_active_case(self.cases.get(self.active_case.id))

    def require_case(self, parent: QWidget) -> Case | None:
        """The active case. Without one, a short question about permission creates it; None if that is cancelled."""
        case = self.active_case
        if case is None:
            fields = ask_permission(parent, self.config.operator_name)
            if fields is None:
                return None
            case = self.cases.create_case(**fields)
            self.set_active_case(case)
            self.data_changed.emit()
        if not case.is_authorized:
            QMessageBox.warning(parent, "Case not authorized", "The active case is closed or has no recorded authorization.")
            return None
        return case
