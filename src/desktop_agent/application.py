"""Application bootstrap: wires settings, storage, agent stack and the Qt GUI."""

from __future__ import annotations

import argparse
import sys

from .utils.platform import enable_dpi_awareness


def build_agent_stack(settings, repo, token, overlay, bridge, emit, mock: bool, scenario: str = "notepad"):
    """Create runtime + planner + agent for ONE task from the *current* settings."""
    from .agent.graph import DesktopAgent
    from .agent.planner import Planner
    from .runtime import DesktopRuntime

    if mock:
        from .execution.mock_desktop import consequential_scenario, notepad_scenario
        from .llm.mock_provider import ScenarioMockProvider, notepad_demo_steps, send_demo_steps

        desktop = consequential_scenario() if scenario == "send" else notepad_scenario()
        backend = desktop.backend()
        steps = send_demo_steps() if scenario == "send" else notepad_demo_steps()
        llm = ScenarioMockProvider(steps, final_summary="Simulation finished.")
        vision = None
    elif settings.llm_mode == "offline":
        from .backend import create_real_backend
        from .llm.ollama_provider import OllamaConfig, OllamaProvider

        backend = create_real_backend()
        llm = OllamaProvider(OllamaConfig.from_settings(settings))
        vision = None
    else:
        from .backend import create_real_backend
        from .llm.azure_provider import AzureConfig, AzureOpenAIProvider

        backend = create_real_backend()
        llm = AzureOpenAIProvider(AzureConfig.from_settings(settings))
        vision = (
            AzureOpenAIProvider(AzureConfig.from_settings(settings, settings.azure_openai_vision_deployment))
            if settings.azure_openai_vision_deployment
            else None
        )
    runtime = DesktopRuntime(
        settings,
        backend,
        token,
        overlay,
        bridge.approval_handler,
        bridge.user_input_handler,
        vision_provider=vision,
    )
    planner = Planner(llm, settings, vision)
    if mock:
        planner.main_supports_images = False
    return DesktopAgent(runtime, planner, settings, repo, emit)


def test_azure_connection(settings) -> str:
    """Used by the Settings tab and scripts/check_azure.py."""
    from .llm.azure_provider import AzureConfig, AzureOpenAIProvider
    from .llm.base import LLMError
    from .llm.capabilities import detect_capabilities

    if not (settings.azure_openai_endpoint and settings.api_key and settings.azure_openai_deployment):
        return "Azure is not configured: set AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY and AZURE_OPENAI_DEPLOYMENT."
    config = AzureConfig.from_settings(settings)
    try:
        provider = AzureOpenAIProvider(config)
        vision = (
            AzureOpenAIProvider(AzureConfig.from_settings(settings, settings.azure_openai_vision_deployment))
            if settings.azure_openai_vision_deployment
            else None
        )
    except LLMError as exc:
        return str(exc)
    return detect_capabilities(provider, config, vision).format()


def test_ollama_connection(settings) -> str:
    """Test connectivity, model availability, text, image and JSON capabilities on an Ollama server."""
    from .llm.base import LLMError
    from .llm.capabilities import detect_capabilities
    from .llm.ollama_provider import OllamaConfig, OllamaProvider

    if not settings.ollama_base_url.strip():
        return "Ollama is not configured: enter the Ollama server URL and select a model."
    if not settings.ollama_model.strip():
        return "Ollama is not configured: select a model from the Ollama server."
    config = OllamaConfig.from_settings(settings)
    try:
        provider = OllamaProvider(config)
    except LLMError as exc:
        return str(exc)
    return detect_capabilities(provider, config).format()


def test_llm_connection(settings) -> str:
    """Dispatch connection testing based on the active online/offline provider mode."""
    if settings.llm_mode == "offline":
        return test_ollama_connection(settings)
    return test_azure_connection(settings)


class AppController:
    """Builds and owns every GUI-side object. Separate from ``run_gui`` so tests can drive it."""

    def __init__(
        self,
        settings,
        mock: bool = False,
        scenario: str = "notepad",
        register_hotkeys: bool = True,
        db_path=None,
    ):
        from PySide6.QtCore import QObject, QThread, Signal

        from .execution.cancellation import CancellationToken
        from .execution.control_lock import ControlLock
        from .safety.emergency_stop import EmergencyStop
        from .storage.database import Database
        from .storage.task_repository import TaskRepository
        from .ui.cursor_overlay import CursorHaloOverlay
        from .ui.floating_panel import FloatingPanel
        from .ui.main_window import MainWindow
        from .ui.overlay_controller import OverlayController
        from .ui.settings_page import apply_saved_preferences
        from .ui.target_overlay import TargetBoxOverlay
        from .ui.worker import AgentWorker, UiBridge
        from .utils.logging import get_logger

        log = get_logger("app")
        self.settings, self.mock = settings, mock
        self.db = Database(db_path or settings.database_path)
        self.repo = TaskRepository(self.db)
        apply_saved_preferences(settings, self.repo)
        self.repo.purge_older_than(settings.history_retention_days)

        self.token = CancellationToken()
        self.panel = FloatingPanel()
        self.overlay = OverlayController(CursorHaloOverlay(), TargetBoxOverlay(), self.panel)
        self.bridge = UiBridge(self.token)
        self.lock = ControlLock()
        self.window = MainWindow(
            settings,
            self.repo,
            self.token,
            self.panel,
            simulated=mock,
            capability_tester=None if mock else test_llm_connection,
        )

        self.thread = QThread()
        self.worker = AgentWorker(
            lambda emit: build_agent_stack(
                settings, self.repo, self.token, self.overlay, self.bridge, emit, mock, scenario
            ),
            self.lock,
            self.token,
        )
        self.worker.moveToThread(self.thread)

        class Dispatch(QObject):  # carries the start signal into the worker thread (queued connection)
            start = Signal(str)

        self._dispatch = Dispatch()
        self._dispatch.start.connect(self.worker.run_task)
        self.thread.start()

        self.worker.event.connect(self.window.on_event)
        self.worker.finished.connect(lambda _r: self.overlay.set_active(False))
        self.bridge.approval_requested.connect(self.window.on_approval_requested)
        self.bridge.input_requested.connect(self.window.on_input_requested)
        self.overlay.target_changed.connect(self.window.on_target_changed)
        self.window.run_requested.connect(self._on_run)

        class HotkeyBridge(QObject):  # pynput threads reach Qt only through queued signals
            stopped = Signal()
            paused = Signal(bool)

        self._hk = HotkeyBridge()
        self._hk.stopped.connect(self.window.notify_emergency_stop)
        self._hk.paused.connect(self.window.notify_hotkey_pause)
        self.emergency = EmergencyStop(
            self.token,
            settings.emergency_stop_hotkey,
            settings.pause_hotkey,
            self._hk.stopped.emit,
            self._hk.paused.emit,
        )
        if register_hotkeys:
            try:
                self.emergency.start()
            except Exception:  # noqa: BLE001
                log.exception("could not register global hotkeys; the Stop button still works")

    def _on_run(self, text: str) -> None:
        self.overlay.set_active(True)
        self._dispatch.start.emit(text)

    def shutdown(self) -> None:
        self.token.cancel("Application exiting")
        self.emergency.stop()
        self.thread.quit()
        self.thread.wait(5000)
        self.overlay.set_active(False)
        self.db.close()


def run_gui(mock: bool, scenario: str) -> int:
    import logging

    from PySide6.QtCore import QLoggingCategory, QTimer
    from PySide6.QtWidgets import QApplication

    from .config import get_settings
    from .ui.theme import STYLESHEET
    from .utils.logging import setup_logging

    QLoggingCategory.setFilterRules("qt.qpa.window=false")  # DPI awareness is set by us, before Qt starts
    app = QApplication(sys.argv)
    app.setApplicationName("Desktop AI Agent")
    app.setStyleSheet(STYLESHEET)
    settings = get_settings()
    log = setup_logging(settings.log_path, settings.log_level)
    log.info("DPI awareness: %s | mock=%s", DPI_MODE, mock)
    controller = AppController(settings, mock, scenario)
    controller.window.show()
    QTimer.singleShot(0, controller.window.activateWindow)
    code = app.exec()
    controller.shutdown()
    logging.shutdown()
    return code


DPI_MODE = "unset"


def main(argv: list[str] | None = None) -> int:
    global DPI_MODE
    parser = argparse.ArgumentParser(
        prog="desktop-ai-agent", description="AI agent that visibly operates the Windows desktop."
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="simulation mode: scripted model + simulated desktop, no Azure and no real input",
    )
    parser.add_argument(
        "--scenario", choices=["notepad", "send"], default="notepad", help="simulation scenario (with --mock)"
    )
    parser.add_argument(
        "--mcp", action="store_true", help="run the optional MCP server (stdio) instead of the GUI"
    )
    args = parser.parse_args(argv)
    DPI_MODE = enable_dpi_awareness()  # must happen before any GUI object exists
    if args.mcp:
        from .mcp.server import run_stdio

        return run_stdio()
    return run_gui(args.mock, args.scenario)


if __name__ == "__main__":
    raise SystemExit(main())
