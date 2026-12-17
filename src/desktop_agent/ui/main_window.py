"""Main application window."""

from __future__ import annotations

import concurrent.futures

from PIL import Image
from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..config import Settings
from ..execution.cancellation import CancellationToken
from ..models import Rect
from ..safety.approvals import ApprovalRequest
from ..storage.task_repository import TaskRepository
from .action_timeline import ActionTimeline
from .approval_dialog import ApprovalDialog, UserInputDialog
from .floating_panel import FloatingPanel
from .history_page import HistoryPage
from .settings_page import SettingsPage
from .theme import STATUS_COLORS

PRIVACY_TEXT = (
    "While a task runs, screenshots of your desktop (and a list of visible UI elements) are sent to the Azure "
    "OpenAI deployment you configured so the model can decide what to do.\n\n"
    "Close or hide anything confidential before starting. Passwords and codes are never typed by the agent; "
    "you enter them yourself. You can stop at any time with the Stop button or the emergency hotkey "
    "({hotkey}).\n\nContinue?"
)


def pil_to_pixmap(image: Image.Image) -> QPixmap:
    rgba = image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimage = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888).copy()
    return QPixmap.fromImage(qimage)


class MainWindow(QMainWindow):
    run_requested = Signal(str)

    def __init__(
        self,
        settings: Settings,
        repo: TaskRepository,
        token: CancellationToken,
        panel: FloatingPanel,
        simulated: bool = False,
        capability_tester=None,
    ) -> None:
        super().__init__()
        self.settings, self.repo, self.token, self.panel, self.simulated = (
            settings,
            repo,
            token,
            panel,
            simulated,
        )
        self.setWindowTitle("Desktop AI Agent" + (" - SIMULATION MODE" if simulated else ""))
        self.resize(1180, 820)
        self._running = False
        self._paused = False
        self._preview_image: Image.Image | None = None
        self._preview_region: Rect | None = None
        self._target: Rect | None = None

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        if simulated:
            banner = QLabel(
                "SIMULATION MODE - scripted model and simulated desktop. No real mouse, keyboard or screen is used."
            )
            banner.setObjectName("banner")
            banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
            outer.addWidget(banner)

        self.tabs = QTabWidget()
        outer.addWidget(self.tabs)
        self.tabs.addTab(self._build_run_tab(), "Task")
        self.settings_page = SettingsPage(settings, repo, capability_tester)
        self.tabs.addTab(self.settings_page, "Settings")
        self.history_page = HistoryPage(repo)
        self.tabs.addTab(self.history_page, "History")

        panel.pause_clicked.connect(self.pause)
        panel.resume_clicked.connect(self.resume)
        panel.stop_clicked.connect(self.stop)
        panel.show_main_clicked.connect(self.restore_from_floating)
        self._update_buttons()

    # ------------------------------------------------------------------ layout
    def _build_run_tab(self) -> QWidget:
        tab = QWidget()
        self.instruction = QPlainTextEdit()
        self.instruction.setPlaceholderText(
            "Describe what the agent should do on your computer, e.g. "
            '"Open Notepad, type Hello, and show me the result."'
        )
        self.instruction.setMaximumHeight(110)
        self.run_btn = QPushButton("Run Task")
        self.run_btn.setObjectName("primary")
        self.pause_btn = QPushButton("Pause")
        self.resume_btn = QPushButton("Resume")
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("danger")
        self.floating_cb = QCheckBox("Minimize to the floating panel while running")
        self.floating_cb.setChecked(True)
        self.status_label = QLabel("Idle")
        self.status_label.setObjectName("status")
        self.step_label = QLabel("")
        self.step_label.setObjectName("muted")
        self.operation_label = QLabel("")
        self.operation_label.setWordWrap(True)
        self.run_btn.clicked.connect(self._on_run_clicked)
        self.pause_btn.clicked.connect(self.pause)
        self.resume_btn.clicked.connect(self.resume)
        self.stop_btn.clicked.connect(self.stop)

        buttons = QHBoxLayout()
        for b in (self.run_btn, self.pause_btn, self.resume_btn, self.stop_btn):
            buttons.addWidget(b)
        buttons.addStretch()
        buttons.addWidget(self.floating_cb)
        status_row = QHBoxLayout()
        status_row.addWidget(self.status_label)
        status_row.addWidget(self.step_label)
        status_row.addStretch()

        self.plan_list = QListWidget()
        self.done_list = QListWidget()
        plan_box = QGroupBox("Proposed plan (not yet verified)")
        QVBoxLayout(plan_box).addWidget(self.plan_list)
        done_box = QGroupBox("Verified progress")
        QVBoxLayout(done_box).addWidget(self.done_list)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(plan_box)
        left_layout.addWidget(done_box)

        self.timeline = ActionTimeline()
        timeline_box = QGroupBox("Live action timeline")
        QVBoxLayout(timeline_box).addWidget(self.timeline)

        self.preview = QLabel("No screenshot yet")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(200)
        self.preview.setStyleSheet("background: #0e1117; border: 1px solid #2d3345; border-radius: 6px;")
        self.preview_cb = QCheckBox("Show live screenshot preview")
        self.preview_cb.setChecked(True)
        preview_box = QGroupBox("Latest observation")
        pv = QVBoxLayout(preview_box)
        pv.addWidget(self.preview_cb)
        pv.addWidget(self.preview)

        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(timeline_box)
        right.addWidget(preview_box)
        right.setSizes([380, 280])
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([360, 760])

        layout = QVBoxLayout(tab)
        layout.addWidget(self.instruction)
        layout.addLayout(buttons)
        layout.addLayout(status_row)
        layout.addWidget(self.operation_label)
        layout.addWidget(split, 1)
        return tab

    # ------------------------------------------------------------------ run control
    def _on_run_clicked(self) -> None:
        text = self.instruction.toPlainText().strip()
        if not text or self._running:
            return
        if not self.simulated:
            if not self.settings.llm_configured:
                if self.settings.llm_mode == "offline":
                    QMessageBox.warning(
                        self,
                        "Ollama not configured",
                        "Set the Ollama URL and select a model in the Settings tab, then try again. "
                        "You can also run with --mock to try the app without a model.",
                    )
                else:
                    QMessageBox.warning(
                        self,
                        "Azure OpenAI not configured",
                        "Set the endpoint, deployment and API key in the Settings tab (or .env), then try again. "
                        "You can also run with --mock to try the app without credentials.",
                    )
                self.tabs.setCurrentWidget(self.settings_page)
                return
            if self.settings.llm_mode == "online" and self.repo.get_setting("privacy_ack") != "1":
                answer = QMessageBox.question(
                    self,
                    "Screenshots are sent to Azure OpenAI",
                    PRIVACY_TEXT.format(hotkey=self.settings.emergency_stop_hotkey),
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                self.repo.set_setting("privacy_ack", "1")
        self.token.reset()  # the user explicitly started a new task: a previous emergency stop ends here
        self.timeline.reset()
        self.plan_list.clear()
        self.done_list.clear()
        self.panel.set_task(text)
        self.panel.set_step(0)
        self._set_running(True)
        if self.floating_cb.isChecked():
            self.showMinimized()
        self.run_requested.emit(text)

    @Slot()
    def pause(self) -> None:
        if self._running:
            self.token.pause("button")
            self._paused = True
            self.set_phase("Paused")
            self._update_buttons()

    @Slot()
    def resume(self) -> None:
        if self._running:
            self.token.resume()
            self._paused = False
            self.set_phase("Observing")
            self._update_buttons()

    @Slot()
    def stop(self) -> None:
        if self._running:
            self.token.cancel("Stopped by user")
            self.operation_label.setText("Stopping...")

    @Slot()
    def restore_from_floating(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def notify_hotkey_pause(self, paused: bool) -> None:
        self._paused = paused
        self.set_phase("Paused" if paused else "Observing")
        self._update_buttons()

    def notify_emergency_stop(self) -> None:
        self.operation_label.setText(
            "EMERGENCY STOP - all desktop actions halted. Start a new task to continue."
        )

    def _set_running(self, running: bool) -> None:
        self._running = running
        if not running:
            self._paused = False
        self.panel.set_running(running, self._paused)
        self._update_buttons()

    def _update_buttons(self) -> None:
        self.run_btn.setEnabled(not self._running)
        self.instruction.setReadOnly(self._running)
        self.pause_btn.setEnabled(self._running and not self._paused)
        self.resume_btn.setEnabled(self._running and self._paused)
        self.stop_btn.setEnabled(self._running)
        self.panel.set_running(self._running, self._paused)

    # ------------------------------------------------------------------ events from the agent
    def set_phase(self, phase: str, operation: str = "") -> None:
        color = STATUS_COLORS.get(phase, "#4f8cff")
        self.status_label.setText(phase)
        self.status_label.setStyleSheet(f"color: {color};")
        self.panel.set_status(phase)
        if operation:
            self.operation_label.setText(operation)
            self.panel.set_operation(operation)

    @Slot(object)
    def on_event(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "phase":
            self.set_phase(event["phase"], event.get("operation", ""))
        elif kind == "timeline":
            self.timeline.add(event["text"], event.get("outcome", ""), event.get("time"))
        elif kind == "plan":
            self.plan_list.clear()
            self.plan_list.addItems([f"â˜  {s}" for s in event["plan"]])
            self.done_list.clear()
            self.done_list.addItems([f"âœ”  {s}" for s in event["completed"]])
        elif kind == "step":
            self.step_label.setText(f"Step {event['step']}")
            self.panel.set_step(event["step"])
        elif kind == "screenshot":
            self._preview_image, self._preview_region = event["image"], event["region"]
            if self.preview_cb.isChecked():
                self._render_preview()
        elif kind == "finished":
            self._on_finished(event)

    def _on_finished(self, event: dict) -> None:
        status = event.get("status", "failed")
        self._set_running(False)
        self.set_phase(
            "Completed" if status == "completed" else ("Idle" if status == "cancelled" else "Failed"),
            event.get("summary", ""),
        )
        self.history_page.reload()
        self.restore_from_floating()

    @Slot(object)
    def on_target_changed(self, rect: Rect | None) -> None:
        self._target = rect
        if self.preview_cb.isChecked() and self._preview_image is not None:
            self._render_preview()

    def _render_preview(self) -> None:
        if self._preview_image is None:
            return
        pixmap = pil_to_pixmap(self._preview_image)
        if self._target is not None and self._preview_region is not None:
            region = self._preview_region
            sx, sy = pixmap.width() / max(1, region.width), pixmap.height() / max(1, region.height)
            painter = QPainter(pixmap)
            painter.setPen(QPen(QColor(255, 196, 0), max(3, pixmap.width() // 400)))
            painter.drawRect(
                int((self._target.left - region.left) * sx),
                int((self._target.top - region.top) * sy),
                int(self._target.width * sx),
                int(self._target.height * sy),
            )
            painter.end()
        self.preview.setPixmap(
            pixmap.scaled(
                self.preview.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    # ------------------------------------------------------------------ dialogs requested by the agent thread
    @Slot(object, object)
    def on_approval_requested(self, request: ApprovalRequest, future: concurrent.futures.Future) -> None:
        self.restore_for_dialog()
        dialog = ApprovalDialog(request, self)
        granted = dialog.exec() == ApprovalDialog.DialogCode.Accepted
        if not future.cancelled():
            future.set_result(granted)

    @Slot(str, bool, object)
    def on_input_requested(self, question: str, sensitive: bool, future: concurrent.futures.Future) -> None:
        self.restore_for_dialog()
        dialog = UserInputDialog(question, sensitive, self)
        accepted = dialog.exec() == UserInputDialog.DialogCode.Accepted
        if not future.cancelled():
            future.set_result((dialog.answer() if not sensitive else "") if accepted else None)

    def restore_for_dialog(self) -> None:
        # Dialogs are stay-on-top; no need to restore the whole window.
        pass

    # ------------------------------------------------------------------ shutdown
    def closeEvent(self, event) -> None:  # noqa: N802
        if self._running:
            answer = QMessageBox.question(self, "Task running", "A task is still running. Stop it and exit?")
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.token.cancel("Application closing")
        self.panel.hide()
        event.accept()
