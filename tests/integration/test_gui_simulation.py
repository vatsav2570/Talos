"""Drives the real PySide6 GUI (offscreen) in simulation mode: no real input, no Azure."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QDialog

from desktop_agent.application import AppController


@pytest.fixture
def controller(qtbot, fast_settings, tmp_path):
    ctrl = AppController(
        fast_settings, mock=True, scenario="notepad", register_hotkeys=False, db_path=tmp_path / "gui.sqlite3"
    )
    qtbot.addWidget(ctrl.window)
    yield ctrl
    ctrl.shutdown()


def _run(qtbot, ctrl, text="Open Notepad and type a greeting"):
    ctrl.window.floating_cb.setChecked(False)
    ctrl.window.instruction.setPlainText(text)
    ctrl.window.run_btn.click()
    qtbot.waitUntil(lambda: ctrl.window._running, timeout=3000)
    qtbot.waitUntil(lambda: not ctrl.window._running, timeout=40000)


def test_simulated_task_runs_and_updates_the_ui(qtbot, controller):
    window = controller.window
    assert "SIMULATION" in window.windowTitle()
    _run(qtbot, controller)
    assert window.status_label.text() == "Completed"
    assert window.timeline.rowCount() >= 6
    assert window.plan_list.count() >= 1
    assert window._preview_image is not None  # screenshot preview received
    rows = controller.repo.list_tasks()
    assert rows and rows[0]["status"] == "completed"
    assert window.history_page.table.rowCount() == 1  # history tab refreshed
    assert not controller.token.is_cancelled
    assert not window.stop_btn.isEnabled() and window.run_btn.isEnabled()


def test_stop_button_cancels_and_does_not_auto_resume(qtbot, controller):
    window = controller.window
    window.floating_cb.setChecked(False)
    window.instruction.setPlainText("long task")
    window.run_btn.click()
    qtbot.waitUntil(lambda: window._running, timeout=3000)
    window.stop_btn.click()
    qtbot.waitUntil(lambda: not window._running, timeout=40000)
    assert controller.token.is_cancelled
    assert controller.repo.list_tasks()[0]["status"] in {
        "cancelled",
        "completed",
    }  # may finish before the stop lands
    # a new task is only possible through an explicit user action which resets the token
    assert window.run_btn.isEnabled()


def test_approval_dialog_flow_blocks_until_user_decides(qtbot, fast_settings, tmp_path, monkeypatch):
    from desktop_agent.ui import main_window

    shown: list = []

    def fake_exec(self):
        shown.append(self._request if hasattr(self, "_request") else True)
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(main_window.ApprovalDialog, "exec", fake_exec)
    ctrl = AppController(
        fast_settings, mock=True, scenario="send", register_hotkeys=False, db_path=tmp_path / "a.sqlite3"
    )
    qtbot.addWidget(ctrl.window)
    try:
        _run(qtbot, ctrl, "send the mail")
        assert shown, "the approval dialog must be shown before the consequential click"
        timeline = [ctrl.window.timeline.item(r, 1).text() for r in range(ctrl.window.timeline.rowCount())]
        assert any("denied" in t.lower() for t in timeline)
    finally:
        ctrl.shutdown()


def test_settings_page_never_persists_api_key(qtbot, controller):
    page = controller.window.settings_page
    page.api_key.setText("super-secret-key-123456")
    page.apply()
    stored = controller.repo.all_settings()
    assert all("super-secret" not in v for v in stored.values())
    assert "azure_openai_api_key" not in stored
    assert controller.settings.api_key == "super-secret-key-123456"  # in memory for this session only


def test_settings_online_offline_toggle_and_ollama_model_selection(qtbot, controller):
    from desktop_agent.config import Settings
    from desktop_agent.ui.settings_page import apply_saved_preferences

    page = controller.window.settings_page
    assert page.online_btn.isChecked()
    assert not page.azure_group.isHidden()
    assert page.ollama_group.isHidden()

    fetched_urls: list[str] = []

    def fake_fetcher(url: str) -> list[str]:
        fetched_urls.append(url)
        return ["llama3.2:latest", "qwen2.5-vl:7b"]

    page.ollama_model_fetcher = fake_fetcher

    # Switch to Offline -> hides Azure OpenAI, shows Ollama
    page.offline_btn.click()
    assert page.offline_btn.isChecked()
    assert page.azure_group.isHidden()
    assert not page.ollama_group.isHidden()

    # Enter Ollama URL and commit -> fetches models and populates dropdown
    page.ollama_url.setText("http://localhost:11434")
    page.ollama_url.returnPressed.emit()
    qtbot.waitUntil(lambda: page.ollama_model.count() == 2, timeout=3000)

    assert fetched_urls == ["http://localhost:11434"]
    assert [page.ollama_model.itemText(i) for i in range(page.ollama_model.count())] == [
        "llama3.2:latest",
        "qwen2.5-vl:7b",
    ]

    # Select a model and save
    page.ollama_model.setCurrentText("qwen2.5-vl:7b")
    page.apply()

    assert controller.settings.llm_mode == "offline"
    assert controller.settings.ollama_base_url == "http://localhost:11434"
    assert controller.settings.ollama_model == "qwen2.5-vl:7b"
    assert controller.settings.llm_configured

    restored = Settings(_env_file=None)
    apply_saved_preferences(restored, controller.repo)
    assert restored.llm_mode == "offline"
    assert restored.ollama_base_url == "http://localhost:11434"
    assert restored.ollama_model == "qwen2.5-vl:7b"

    # Toggle back to Online -> shows Azure OpenAI again
    page.online_btn.click()
    assert page.online_btn.isChecked()
    assert not page.azure_group.isHidden()
    assert page.ollama_group.isHidden()
    assert controller.settings.llm_mode == "online"
