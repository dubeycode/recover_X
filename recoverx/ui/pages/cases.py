"""Cases & New Recovery: authorization capture, case list, active-case selection."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QFormLayout, QHBoxLayout, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from recoverx.core.errors import RecoverXError
from recoverx.ui.context import AppContext
from recoverx.ui.widgets import Banner, Card, Page, fill_table, item, make_table, muted


class CasesPage(Page):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__(
            "Cases & New Recovery",
            "Every analysis belongs to a case with recorded owner authorization. Create a case, then choose a source.",
        )
        self.ctx = ctx
        row = QHBoxLayout()
        row.setSpacing(14)

        form_card = Card("New case")
        form = QFormLayout()
        self.customer = QLineEdit()
        self.customer.setPlaceholderText("e.g. customer name or ticket number")
        self.device = QLineEdit()
        self.device.setPlaceholderText("e.g. SanDisk 64GB microSD, Pixel 7")
        self.auth_by = QLineEdit()
        self.auth_by.setPlaceholderText("Name of the owner / authorizing person")
        self.scope = QPlainTextEdit()
        self.scope.setPlaceholderText("Permitted scope, e.g. 'Recover photos from SD card only'")
        self.scope.setFixedHeight(70)
        self.notes = QPlainTextEdit()
        self.notes.setFixedHeight(60)
        form.addRow("Customer reference *", self.customer)
        form.addRow("Device / media", self.device)
        form.addRow("Authorized by *", self.auth_by)
        form.addRow("Authorized scope *", self.scope)
        form.addRow("Operator notes", self.notes)
        form_card.layout_.addLayout(form)
        self.confirm = QCheckBox(
            "I confirm the owner of this device/media (or a documented legal representative)\n"
            "has authorized this examination within the scope above."
        )
        form_card.layout_.addWidget(self.confirm)
        form_card.layout_.addWidget(muted("Do not record PINs, passwords or account credentials. RecoverX never needs them."))
        self.create_btn = QPushButton("Create case and make active")
        self.create_btn.setObjectName("Primary")
        self.create_btn.clicked.connect(self.create_case)
        form_card.layout_.addWidget(self.create_btn)
        row.addWidget(form_card, 2)

        list_card = Card("Cases")
        self.table = make_table(["Case", "Customer", "Device / media", "Authorization", "Status", "Created (UTC)"])
        self.table.doubleClicked.connect(self.activate_selected)
        list_card.layout_.addWidget(self.table)
        btns = QHBoxLayout()
        self.activate_btn = QPushButton("Set as active case")
        self.activate_btn.clicked.connect(self.activate_selected)
        self.close_btn = QPushButton("Close case")
        self.close_btn.setObjectName("Danger")
        self.close_btn.clicked.connect(self.close_selected)
        btns.addWidget(self.activate_btn)
        btns.addWidget(self.close_btn)
        btns.addStretch(1)
        list_card.layout_.addLayout(btns)
        row.addWidget(list_card, 3)
        self.body.addLayout(row, 1)

        nxt = QVBoxLayout()
        nxt.addWidget(Banner(
            "<b>Next step - choose a source:</b> &nbsp; <b>Android Devices</b> exports files that currently exist in "
            "shared storage (not deleted internal data). &nbsp; <b>SD Card Recovery</b> analyzes a disk image of a "
            "card or USB drive and carves deleted JPG/PNG/PDF files. &nbsp; Backup analysis is planned.", info=True))
        self.body.addLayout(nxt)

    def refresh(self) -> None:
        cases = self.ctx.cases.list_cases()
        fill_table(self.table, [
            [item(c.case_number, data=c.id), item(c.customer_reference), item(c.device_reference),
             item(c.authorization_status, status="authorized" if c.authorization_status == "authorized" else "failed"),
             item(c.case_status), item(c.created_at.replace("T", " ")[:19])]
            for c in cases
        ])

    def _selected_id(self) -> int | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        return self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)

    def create_case(self) -> None:
        try:
            case = self.ctx.cases.create_case(
                customer_reference=self.customer.text(), device_reference=self.device.text(),
                authorized_by=self.auth_by.text(), authorization_scope=self.scope.toPlainText(),
                owner_authorization_confirmed=self.confirm.isChecked(), operator_notes=self.notes.toPlainText(),
            )
        except RecoverXError as exc:
            QMessageBox.warning(self, "Cannot create case", str(exc))
            return
        for w in (self.customer, self.device, self.auth_by):
            w.clear()
        self.scope.clear()
        self.notes.clear()
        self.confirm.setChecked(False)
        self.ctx.set_active_case(case)
        self.ctx.data_changed.emit()
        self.refresh()

    def activate_selected(self) -> None:
        cid = self._selected_id()
        if cid is not None:
            self.ctx.set_active_case(self.ctx.cases.get(cid))

    def close_selected(self) -> None:
        cid = self._selected_id()
        if cid is None:
            return
        if QMessageBox.question(self, "Close case", "Close this case? No further scans or exports will be allowed.") \
                != QMessageBox.StandardButton.Yes:
            return
        self.ctx.cases.close_case(cid)
        if self.ctx.active_case and self.ctx.active_case.id == cid:
            self.ctx.reload_active_case()
        self.refresh()
