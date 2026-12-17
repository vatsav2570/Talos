"""Settings tab. Secrets are never persisted by the app; only non-secret preferences go to SQLite."""

from __future__ import annotations

import threading

from pydantic import SecretStr
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..config import Settings
from ..llm.ollama_provider import list_ollama_models
from ..storage.task_repository import TaskRepository
from ..utils.logging import redact, register_secret

# Settings attributes persisted as non-secret preferences
PERSISTED = [
    "llm_mode",
    "azure_openai_endpoint",
    "azure_openai_deployment",
    "azure_openai_api_mode",
    "azure_openai_api_version",
    "azure_openai_vision_deployment",
    "ollama_base_url",
    "ollama_model",
    "cursor_movement_duration",
    "action_preview_delay",
    "max_agent_steps",
    "grounding_mode",
    "save_screenshots",
    "enable_confirmations",
    "emergency_stop_hotkey",
    "pause_hotkey",
    "use_set_of_mark",
    "history_retention_days",
]


class _TestSignals(QObject):
    done = Signal(str, str)  # (mode, output)


class _FetchSignals(QObject):
    done = Signal(int, str, object, str)  # (seq, url, models_list, error)


def apply_saved_preferences(settings: Settings, repo: TaskRepository) -> None:
    """Overlay stored UI preferences on the settings (env/.env still wins for secrets)."""
    saved = repo.all_settings()
    for name in PERSISTED:
        if name not in saved:
            continue
        current = getattr(settings, name)
        raw = saved[name]
        try:
            value = (raw == "true") if isinstance(current, bool) else type(current)(raw)
            setattr(settings, name, value)
        except (TypeError, ValueError):
            continue


class SettingsPage(QWidget):
    def __init__(
        self,
        settings: Settings,
        repo: TaskRepository,
        capability_tester=None,
        ollama_model_fetcher=None,
    ) -> None:
        super().__init__()
        self.settings, self.repo = settings, repo
        self.capability_tester = capability_tester  # callable(Settings) -> str
        self.ollama_model_fetcher = ollama_model_fetcher or list_ollama_models
        self._signals = _TestSignals(self)
        self._signals.done.connect(self._show_test_result)
        self._fetch_signals = _FetchSignals(self)
        self._fetch_signals.done.connect(self._on_models_fetched)
        self._fetch_seq = 0
        self._last_fetched_url = ""

        # --- Online / Offline toggle -----------------------------------------
        self.online_btn = QPushButton("Online")
        self.online_btn.setCheckable(True)
        self.online_btn.setObjectName("modeToggle")
        self.online_btn.setToolTip("Use Azure OpenAI (cloud)")
        self.offline_btn = QPushButton("Offline")
        self.offline_btn.setCheckable(True)
        self.offline_btn.setObjectName("modeToggle")
        self.offline_btn.setToolTip("Use Ollama (local/offline server)")

        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_group.addButton(self.online_btn)
        self.mode_group.addButton(self.offline_btn)

        self.mode_hint = QLabel("")
        self.mode_hint.setObjectName("muted")
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Mode"))
        mode_row.addWidget(self.online_btn)
        mode_row.addWidget(self.offline_btn)
        mode_row.addSpacing(8)
        mode_row.addWidget(self.mode_hint)
        mode_row.addStretch()

        # --- Online: Azure OpenAI --------------------------------------------
        self.endpoint = QLineEdit(settings.azure_openai_endpoint)
        self.deployment = QLineEdit(settings.azure_openai_deployment)
        self.mode = QComboBox()
        self.mode.addItems(["responses", "chat"])
        self.mode.setCurrentText(settings.azure_openai_api_mode)
        self.api_version = QLineEdit(settings.azure_openai_api_version)
        self.api_version.setPlaceholderText("empty = Azure OpenAI v1 API")
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setPlaceholderText(
            "set (from environment/.env)" if settings.api_key else "paste key for this session"
        )
        self.vision = QLineEdit(settings.azure_openai_vision_deployment)
        self.vision.setPlaceholderText("optional - only if the main deployment cannot read images")
        self.test_btn = QPushButton("Test Azure connection")
        self.test_output = QPlainTextEdit()
        self.test_output.setReadOnly(True)
        self.test_output.setMaximumHeight(150)

        self.azure_group = QGroupBox("Azure OpenAI")
        form = QFormLayout(self.azure_group)
        for label, widget in [
            ("Endpoint", self.endpoint),
            ("Deployment", self.deployment),
            ("API mode", self.mode),
            ("API version", self.api_version),
            ("API key", self.api_key),
            ("Vision deployment", self.vision),
        ]:
            form.addRow(label, widget)
        note = QLabel(
            "The API key is kept in memory for this session only. For persistence use the AZURE_OPENAI_API_KEY "
            "environment variable or .env (never stored in the database)."
        )
        note.setWordWrap(True)
        note.setObjectName("muted")
        form.addRow(note)
        form.addRow(self.test_btn)
        form.addRow(self.test_output)

        # --- Offline: Ollama -------------------------------------------------
        self.ollama_url = QLineEdit(settings.ollama_base_url)
        self.ollama_url.setPlaceholderText("http://localhost:11434")
        self.fetch_models_btn = QPushButton("Fetch models")
        url_row = QHBoxLayout()
        url_row.setContentsMargins(0, 0, 0, 0)
        url_row.addWidget(self.ollama_url, 1)
        url_row.addWidget(self.fetch_models_btn)
        url_container = QWidget()
        url_container.setLayout(url_row)

        self.ollama_model = QComboBox()
        self.ollama_model.setPlaceholderText("Enter Ollama URL above to list models")
        if settings.ollama_model.strip():
            self.ollama_model.addItem(settings.ollama_model.strip())
            self.ollama_model.setCurrentText(settings.ollama_model.strip())

        self.ollama_status = QLabel("Enter your Ollama server URL to load available models.")
        self.ollama_status.setWordWrap(True)
        self.ollama_status.setObjectName("muted")

        self.ollama_test_btn = QPushButton("Test Ollama connection")
        self.ollama_test_output = QPlainTextEdit()
        self.ollama_test_output.setReadOnly(True)
        self.ollama_test_output.setMaximumHeight(150)

        self.ollama_group = QGroupBox("Ollama (Offline)")
        ollama_form = QFormLayout(self.ollama_group)
        ollama_form.addRow("Ollama URL", url_container)
        ollama_form.addRow("Model", self.ollama_model)
        ollama_form.addRow(self.ollama_status)
        ollama_form.addRow(self.ollama_test_btn)
        ollama_form.addRow(self.ollama_test_output)

        self._url_timer = QTimer(self)
        self._url_timer.setSingleShot(True)
        self._url_timer.setInterval(650)
        self._url_timer.timeout.connect(self._on_url_debounce)

        # --- Agent behaviour -------------------------------------------------
        self.speed = QDoubleSpinBox()
        self.speed.setRange(0.05, 10)
        self.speed.setSingleStep(0.1)
        self.speed.setSuffix(" s per move")
        self.speed.setValue(settings.cursor_movement_duration)
        self.highlight = QDoubleSpinBox()
        self.highlight.setRange(0, 10)
        self.highlight.setSingleStep(0.1)
        self.highlight.setSuffix(" s")
        self.highlight.setValue(settings.action_preview_delay)
        self.max_steps = QSpinBox()
        self.max_steps.setRange(1, 500)
        self.max_steps.setValue(settings.max_agent_steps)
        self.grounding = QComboBox()
        self.grounding.addItems(["hybrid", "uia_only", "vision_only"])
        self.grounding.setCurrentText(settings.grounding_mode)
        self.save_shots = QCheckBox("Save screenshots to disk (debugging only)")
        self.save_shots.setChecked(settings.save_screenshots)
        self.confirm = QCheckBox("Ask before moderate-risk actions (high-risk always asks)")
        self.confirm.setChecked(settings.enable_confirmations)
        self.som = QCheckBox("Annotate screenshots with numbered element boxes (Set-of-Mark)")
        self.som.setChecked(settings.use_set_of_mark)
        self.stop_key = QLineEdit(settings.emergency_stop_hotkey)
        self.pause_key = QLineEdit(settings.pause_hotkey)
        self.retention = QSpinBox()
        self.retention.setRange(0, 3650)
        self.retention.setSuffix(" days (0 = keep)")
        self.retention.setValue(settings.history_retention_days)

        agent = QGroupBox("Agent behaviour")
        form2 = QFormLayout(agent)
        for label, widget in [
            ("Cursor speed", self.speed),
            ("Target highlight duration", self.highlight),
            ("Maximum steps", self.max_steps),
            ("Grounding mode", self.grounding),
            ("Emergency stop hotkey", self.stop_key),
            ("Pause/resume hotkey", self.pause_key),
            ("History retention", self.retention),
        ]:
            form2.addRow(label, widget)
        form2.addRow(self.som)
        form2.addRow(self.confirm)
        form2.addRow(self.save_shots)

        self.save_btn = QPushButton("Apply and save preferences")
        self.save_btn.setObjectName("primary")
        self.status = QLabel("")
        self.status.setObjectName("muted")
        layout = QVBoxLayout(self)
        layout.addLayout(mode_row)
        layout.addWidget(self.azure_group)
        layout.addWidget(self.ollama_group)
        layout.addWidget(agent)
        layout.addWidget(self.save_btn)
        layout.addWidget(self.status)
        layout.addStretch()

        self.online_btn.toggled.connect(self._on_mode_toggled)
        self.offline_btn.toggled.connect(self._on_mode_toggled)
        self.ollama_url.textChanged.connect(self._on_ollama_url_changed)
        self.ollama_url.returnPressed.connect(lambda: self.fetch_ollama_models(force=True))
        self.ollama_url.editingFinished.connect(self._on_ollama_url_committed)
        self.fetch_models_btn.clicked.connect(lambda: self.fetch_ollama_models(force=True))
        self.ollama_model.currentTextChanged.connect(self._on_ollama_model_selected)
        self.save_btn.clicked.connect(self.apply)
        self.test_btn.clicked.connect(self._test)
        self.ollama_test_btn.clicked.connect(self._test)

        if settings.llm_mode == "offline":
            self.offline_btn.setChecked(True)
        else:
            self.online_btn.setChecked(True)
        self._sync_mode_visibility()

    def current_mode(self) -> str:
        return "offline" if self.offline_btn.isChecked() else "online"

    def _on_mode_toggled(self, checked: bool) -> None:
        if not checked:
            return
        self.settings.llm_mode = self.current_mode()  # type: ignore[assignment]
        self._sync_mode_visibility()
        if (
            self.current_mode() == "offline"
            and self.ollama_url.text().strip()
            and self.ollama_url.text().strip() != self._last_fetched_url
        ):
            self.fetch_ollama_models()

    def _sync_mode_visibility(self) -> None:
        offline = self.current_mode() == "offline"
        self.azure_group.setVisible(not offline)
        self.ollama_group.setVisible(offline)
        self.mode_hint.setText(
            "Ollama (local / offline)" if offline else "Azure OpenAI (cloud)"
        )

    def _on_ollama_url_changed(self, text: str) -> None:
        cleaned = text.strip()
        self.settings.ollama_base_url = cleaned
        if not cleaned:
            self._url_timer.stop()
            return
        if self.current_mode() == "offline":
            self._url_timer.start()

    def _on_url_debounce(self) -> None:
        url = self.ollama_url.text().strip()
        if url and self.current_mode() == "offline" and url != self._last_fetched_url:
            self.fetch_ollama_models()

    def _on_ollama_url_committed(self) -> None:
        self._url_timer.stop()
        url = self.ollama_url.text().strip()
        if url and self.current_mode() == "offline" and url != self._last_fetched_url:
            self.fetch_ollama_models()

    def _on_ollama_model_selected(self, text: str) -> None:
        self.settings.ollama_model = text.strip()

    def fetch_ollama_models(self, force: bool = False) -> None:
        self._url_timer.stop()
        url = self.ollama_url.text().strip()
        if not url:
            self.ollama_status.setText("Enter an Ollama server URL (e.g. http://localhost:11434).")
            return
        if not force and url == self._last_fetched_url:
            return
        self._last_fetched_url = url
        self._fetch_seq += 1
        seq = self._fetch_seq
        self.fetch_models_btn.setEnabled(False)
        self.ollama_status.setText(f"Loading models from {url}...")

        def run() -> None:
            try:
                models = list(self.ollama_model_fetcher(url))
                error = ""
            except Exception as exc:  # noqa: BLE001
                models = []
                error = f"Could not load models: {redact(str(exc))}"
            self._fetch_signals.done.emit(seq, url, models, error)

        threading.Thread(target=run, daemon=True, name="ollama-models").start()

    def _on_models_fetched(self, seq: int, url: str, models: list[str], error: str) -> None:
        if seq != self._fetch_seq:
            return
        self.fetch_models_btn.setEnabled(True)
        if error:
            self._last_fetched_url = ""
            self.ollama_status.setText(error)
            return
        previous = self.ollama_model.currentText().strip() or self.settings.ollama_model.strip()
        self.ollama_model.blockSignals(True)
        self.ollama_model.clear()
        if models:
            self.ollama_model.addItems(models)
            if previous in models:
                self.ollama_model.setCurrentText(previous)
            else:
                self.ollama_model.setCurrentIndex(0)
        self.ollama_model.blockSignals(False)
        self.settings.ollama_base_url = url
        self.settings.ollama_model = self.ollama_model.currentText().strip()
        if models:
            self.ollama_status.setText(f"Found {len(models)} model(s) on {url}. Select a model.")
        else:
            self.ollama_status.setText(
                f"Connected to {url}, but no models are installed (run 'ollama pull <model>')."
            )

    def apply(self) -> None:
        s = self.settings
        s.llm_mode = self.current_mode()  # type: ignore[assignment]
        s.azure_openai_endpoint = self.endpoint.text().strip()
        s.azure_openai_deployment = self.deployment.text().strip()
        s.azure_openai_api_mode = self.mode.currentText()  # type: ignore[assignment]
        s.azure_openai_api_version = self.api_version.text().strip()
        s.azure_openai_vision_deployment = self.vision.text().strip()
        if self.api_key.text().strip():
            s.azure_openai_api_key = SecretStr(self.api_key.text().strip())
            register_secret(self.api_key.text().strip())
            self.api_key.clear()
            self.api_key.setPlaceholderText("set for this session")
        s.ollama_base_url = self.ollama_url.text().strip()
        s.ollama_model = self.ollama_model.currentText().strip()
        s.cursor_movement_duration = self.speed.value()
        s.action_preview_delay = self.highlight.value()
        s.max_agent_steps = self.max_steps.value()
        s.grounding_mode = self.grounding.currentText()  # type: ignore[assignment]
        s.save_screenshots = self.save_shots.isChecked()
        s.enable_confirmations = self.confirm.isChecked()
        s.use_set_of_mark = self.som.isChecked()
        s.emergency_stop_hotkey = self.stop_key.text().strip() or s.emergency_stop_hotkey
        s.pause_hotkey = self.pause_key.text().strip() or s.pause_hotkey
        s.history_retention_days = self.retention.value()
        for name in PERSISTED:
            value = getattr(s, name)
            self.repo.set_setting(
                name, "true" if value is True else "false" if value is False else str(value)
            )
        self.status.setText("Saved. New values apply to the next task (hotkey changes apply after restart).")

    def _test(self) -> None:
        self.apply()
        mode = self.current_mode()
        btn = self.ollama_test_btn if mode == "offline" else self.test_btn
        output = self.ollama_test_output if mode == "offline" else self.test_output
        if self.capability_tester is None:
            output.setPlainText("Connection testing is unavailable in simulation mode.")
            return
        btn.setEnabled(False)
        output.setPlainText("Testing...")

        def run() -> None:
            try:
                text = self.capability_tester(self.settings)
            except Exception as exc:  # noqa: BLE001
                text = f"Test failed: {type(exc).__name__}: {exc}"
            self._signals.done.emit(mode, text)

        threading.Thread(target=run, daemon=True, name=f"{mode}-test").start()

    def _show_test_result(self, mode: str, text: str) -> None:
        btn = self.ollama_test_btn if mode == "offline" else self.test_btn
        output = self.ollama_test_output if mode == "offline" else self.test_output
        output.setPlainText(redact(text))
        btn.setEnabled(True)
