"""Modal confirmation dialogs: consequential actions and requests for user input."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from ..safety.approvals import ApprovalRequest
from .theme import ERR, MUTED, WARN


class ApprovalDialog(QDialog):
    """Shows exactly what the agent is about to do. The default button is *Deny*."""

    def __init__(self, request: ApprovalRequest, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Approval required")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        self.setMinimumWidth(520)
        self.setModal(True)

        header = QLabel("The agent wants to perform a consequential action")
        header.setStyleSheet(f"font-size: 16px; font-weight: 700; color: {WARN};")
        risk = QLabel(f"Risk level: {request.risk}")
        risk.setStyleSheet(f"color: {ERR if request.risk == 'HIGH' else WARN}; font-weight: 600;")

        form = QFormLayout()
        form.addRow("Action:", self._value(request.description or request.action_name))
        form.addRow("Type:", self._value(request.action_name))
        form.addRow("Target:", self._value(request.target))
        form.addRow("In window:", self._value(request.window))
        for key, value in request.details.items():
            form.addRow(f"{key.replace('_', ' ').capitalize()}:", self._value(str(value)))
        reasons = QLabel("\n".join(f"• {r}" for r in request.reasons) or "• flagged by the safety policy")
        reasons.setWordWrap(True)
        reasons.setStyleSheet(f"color: {MUTED};")
        form.addRow("Why:", reasons)

        note = QLabel(
            "Approval applies only to this exact action and target. If the target changes, you will be asked again."
        )
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {MUTED};")

        approve = QPushButton("Approve")
        approve.setObjectName("primary")
        deny = QPushButton("Deny")
        deny.setDefault(True)
        approve.clicked.connect(self.accept)
        deny.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(deny)
        buttons.addWidget(approve)

        layout = QVBoxLayout(self)
        layout.addWidget(header)
        layout.addWidget(risk)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addLayout(buttons)
        deny.setFocus()

    @staticmethod
    def _value(text: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return label


class UserInputDialog(QDialog):
    """Question from the agent. For sensitive requests the user types the secret into the target
    application themselves; nothing is captured here."""

    def __init__(self, question: str, sensitive: bool, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("The agent needs your input")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        self.setMinimumWidth(480)
        self.answer_edit = QLineEdit()
        layout = QVBoxLayout(self)
        text = QLabel(question)
        text.setWordWrap(True)
        layout.addWidget(text)
        ok = QPushButton("Continue" if sensitive else "Send answer")
        ok.setObjectName("primary")
        cancel = QPushButton("Cancel task")
        ok.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        if sensitive:
            hint = QLabel(
                "This looks like a password, code or other secret. Enter it yourself directly in the "
                "application window, then click Continue. It is never shown to or stored by the agent."
            )
            hint.setWordWrap(True)
            hint.setStyleSheet(f"color: {WARN};")
            layout.addWidget(hint)
        else:
            layout.addWidget(self.answer_edit)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(ok)
        layout.addLayout(buttons)

    def answer(self) -> str:
        return self.answer_edit.text()
