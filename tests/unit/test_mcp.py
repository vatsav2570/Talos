"""MCP adapter/server exercised against the mock desktop (no real input, no stdio)."""

from __future__ import annotations

import asyncio
import json
import threading

import pytest
from tests.conftest import make_runtime

from desktop_agent.execution.control_lock import ControlLock
from desktop_agent.execution.mock_desktop import notepad_scenario
from desktop_agent.mcp.adapter import McpDesktopAdapter
from desktop_agent.mcp.server import build_server
from desktop_agent.tools.desktop_tools import build_registry


@pytest.fixture
def adapter(fast_settings):
    desktop = notepad_scenario()
    runtime = make_runtime(fast_settings, desktop)
    stopped = []
    ad = McpDesktopAdapter(
        build_registry(runtime),
        ControlLock(f"Local\\DesktopAIAgentTest{id(desktop)}"),
        lambda: stopped.append(1),
    )
    ad.stopped, ad.desktop = stopped, desktop
    return ad


def test_server_exposes_the_documented_safe_tools(adapter):
    server = build_server(adapter)
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert {
        "capture_screen",
        "get_active_window",
        "get_ui_elements",
        "move_cursor",
        "click_element",
        "click",
        "type_text",
        "press_key",
        "scroll",
        "switch_window",
        "stop_task",
    } <= names
    assert not {n for n in names if "shell" in n or "python" in n or "powershell" in n}


def test_capture_returns_json_and_png_image(adapter):
    content = adapter.call("capture_screen", {})
    assert json.loads(content[0])["ok"] is True
    assert type(content[1]).__name__ == "Image"


def test_mutating_calls_use_the_same_validation_pipeline(adapter):
    blocked = json.loads(adapter.call("keyboard_shortcut", {"keys": ["win", "r"]})[0])
    assert not blocked["ok"]
    stale = json.loads(adapter.call("click", {"x": 5, "y": 5, "observation_id": "obs_9999"})[0])
    assert not stale["ok"]
    assert not [e for e in adapter.desktop.input.events if e[0] in {"click", "hotkey"}]


def test_busy_lock_means_no_competing_input(adapter):
    adapter.call("capture_screen", {})
    held, release = threading.Event(), threading.Event()

    def other_process():
        with adapter.lock.hold():
            held.set()
            release.wait(5)

    t = threading.Thread(target=other_process)
    t.start()
    held.wait(5)
    try:
        result = json.loads(adapter.call("click", {"x": 100, "y": 100})[0])
    finally:
        release.set()
        t.join()
    assert result.get("busy") is True
    assert not [e for e in adapter.desktop.input.events if e[0] == "click"]


def test_stop_task_invokes_callback(adapter):
    assert json.loads(adapter.stop())["ok"]
    assert adapter.stopped == [1]
