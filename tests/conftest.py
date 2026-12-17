"""Shared fixtures. Automated tests NEVER touch the real mouse/keyboard/screen."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from desktop_agent.agent.graph import DesktopAgent
from desktop_agent.agent.planner import Planner
from desktop_agent.config import Settings
from desktop_agent.execution.cancellation import CancellationToken
from desktop_agent.execution.mock_desktop import MockDesktop, notepad_scenario
from desktop_agent.runtime import DesktopRuntime
from desktop_agent.safety.approvals import ApprovalDecision
from desktop_agent.storage.database import Database
from desktop_agent.storage.task_repository import TaskRepository


@pytest.fixture(autouse=True)
def _no_real_input(monkeypatch):
    """Safety net: any attempt to build the real PyAutoGUI backend fails the test."""
    import desktop_agent.execution.input_backend as ib

    def boom(*args, **kwargs):
        raise AssertionError("tests must not construct the real PyAutoGUI backend")

    monkeypatch.setattr(ib.PyAutoGUIBackend, "__init__", boom)


@pytest.fixture
def fast_settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        data_dir=str(tmp_path),
        cursor_movement_duration=0.05,
        action_preview_delay=0.0,
        post_action_delay=0.0,
        max_agent_steps=12,
        max_task_duration_seconds=60,
        max_llm_retries=1,
        verify_completion=True,
    )


@pytest.fixture
def repo(tmp_path) -> TaskRepository:
    return TaskRepository(Database(tmp_path / "test.sqlite3"))


def make_runtime(
    settings: Settings, desktop: MockDesktop, approve: bool | None = True, token=None
) -> DesktopRuntime:
    def handler(request):
        if approve is None:
            return ApprovalDecision(False, request.binding, "no handler")
        return ApprovalDecision(approve, request.binding)

    return DesktopRuntime(
        settings,
        desktop.backend(),
        token or CancellationToken(),
        approval_handler=handler,
        user_input_handler=lambda q, s: "ok",
    )


@pytest.fixture
def notepad_desktop() -> MockDesktop:
    return notepad_scenario()


@pytest.fixture
def agent_factory(fast_settings, repo):
    def build(desktop, llm, approve=True, events=None, token=None):
        runtime = make_runtime(fast_settings, desktop, approve, token)
        # mock desktop has no image-capable model unless the test says so
        planner = Planner(llm, fast_settings)
        planner.main_supports_images = False
        agent = DesktopAgent(
            runtime, planner, fast_settings, repo, emit=(events.append if events is not None else None)
        )
        return agent, runtime

    return build
