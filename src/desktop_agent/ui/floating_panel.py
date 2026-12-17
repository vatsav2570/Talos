"""Small always-on-top control panel shown while the agent works on other applications."""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .cursor_overlay import exclude_from_capture
from .theme import ACCENT, BORDER, PANEL, STATUS_COLORS


class FloatingPanel(QWidget):
    pause_clicked = Signal()
    resume_clicked = Signal()
    stop_clicked = Signal()
    show_main_clicked = Signal()

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setStyleSheet(
            f"FloatingPanel {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px; }}"
        )
        self.setFixedWidth(380)
        self._drag: QPoint | None = None

        self.status = QLabel("Idle")
        self.status.setObjectName("status")
        self.task = QLabel("")
        self.task.setWordWrap(True)
        self.step = QLabel("Step 0")
        self.step.setObjectName("muted")
        self.operation = QLabel("")
        self.operation.setWordWrap(True)
        self.operation.setStyleSheet(f"color: {ACCENT}; font-weight: 600;")

        self.pause_btn = QPushButton("Pause")
        self.resume_btn = QPushButton("Resume")
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("danger")
        self.main_btn = QPushButton("Open")
        for button, signal in (
            (self.pause_btn, self.pause_clicked),
            (self.resume_btn, self.resume_clicked),
            (self.stop_btn, self.stop_clicked),
            (self.main_btn, self.show_main_clicked),
        ):
            button.clicked.connect(signal)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        top = QHBoxLayout()
        top.addWidget(self.status)
        top.addStretch()
        top.addWidget(self.step)
        buttons = QHBoxLayout()
        for button in (self.pause_btn, self.resume_btn, self.stop_btn, self.main_btn):
            buttons.addWidget(button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.addLayout(top)
        layout.addWidget(self.task)
        layout.addWidget(self.operation)
        layout.addLayout(buttons)
        self.set_running(False)
        self.captured_excluded = False

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # Keep the panel out of screenshots; if the OS cannot, the overlay controller hides it instead.
        self.captured_excluded = exclude_from_capture(self)

    def set_task(self, text: str) -> None:
        self.task.setText(text if len(text) < 140 else text[:137] + "...")

    def set_status(self, text: str) -> None:
        self.status.setText(text)
        color = STATUS_COLORS.get(text, ACCENT)
        self.status.setStyleSheet(f"color: {color};")

    def set_step(self, step: int) -> None:
        self.step.setText(f"Step {step}")

    def set_operation(self, text: str) -> None:
        self.operation.setText(text)

    def set_running(self, running: bool, paused: bool = False) -> None:
        self.pause_btn.setEnabled(running and not paused)
        self.resume_btn.setEnabled(running and paused)
        self.stop_btn.setEnabled(running)

    # simple drag-to-move
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._drag = None
