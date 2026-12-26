"""One short question instead of the case form: whose device is it? The answer is recorded as the authorization."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QLabel, QLineEdit, QRadioButton, QVBoxLayout, QWidget,
)

from recoverx.ui.widgets import muted


class PermissionDialog(QDialog):
    """Nothing is selected in advance: the user has to state that the examination is allowed."""

    def __init__(self, parent: QWidget | None, operator: str) -> None:
        super().__init__(parent)
        self.operator = operator
        self.setWindowTitle("Before we start")
        self.setMinimumWidth(440)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 18)
        lay.setSpacing(12)
        title = QLabel("Whose phone or card is this?")
        title.setObjectName("PageTitle")
        lay.addWidget(title)
        self.mine = QRadioButton("It is mine")
        self.other = QRadioButton("It belongs to someone else, and they gave me permission")
        self.owner = QLineEdit()
        self.owner.setPlaceholderText("Name of the owner")
        self.owner.setMaxLength(200)
        self.owner.setVisible(False)
        for w in (self.mine, self.other, self.owner):
            lay.addWidget(w)
        lay.addWidget(muted("RecoverX only reads the device and never needs a PIN or password. Your answer is saved on "
                            "this computer only."))
        buttons = QDialogButtonBox()
        self.start_btn = buttons.addButton("Continue", QDialogButtonBox.ButtonRole.AcceptRole)
        self.start_btn.setObjectName("Primary")
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.mine.toggled.connect(self._changed)
        self.other.toggled.connect(self._changed)
        self.owner.textChanged.connect(self._changed)
        self._changed()

    def _changed(self) -> None:
        self.owner.setVisible(self.other.isChecked())
        self.start_btn.setEnabled(self.mine.isChecked()
                                  or (self.other.isChecked() and bool(self.owner.text().strip())))

    def case_fields(self) -> dict:
        """Arguments for ``CaseService.create_case``."""
        mine = self.mine.isChecked()
        owner = self.operator if mine else self.owner.text().strip()
        return {
            "customer_reference": "My own device" if mine else owner,
            "device_reference": "",
            "authorized_by": owner,
            "authorization_scope": ("Own device" if mine else "Device of the named owner, with permission")
            + ": find, copy and recover files",
            "owner_authorization_confirmed": mine or self.other.isChecked(),
        }


def ask_permission(parent: QWidget | None, operator: str) -> dict | None:
    """The fields of the new case, or None when the user cancelled."""
    dlg = PermissionDialog(parent, operator)
    return dlg.case_fields() if dlg.exec() == QDialog.DialogCode.Accepted else None
