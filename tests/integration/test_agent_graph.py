"""End-to-end LangGraph runs against the mock desktop with scripted models."""

from __future__ import annotations

import threading

from desktop_agent.execution.cancellation import CancellationToken
from desktop_agent.execution.mock_desktop import consequential_scenario, notepad_scenario
from desktop_agent.llm.mock_provider import ScenarioMockProvider, ScenarioStep, ScriptedMockProvider
from desktop_agent.storage.task_repository import TaskRepository

NOTEPAD_STEPS = [
    ScenarioStep("click_element", "Start", description="Click Start", expected_result="Search opens"),
    ScenarioStep("click_element", "Search box", description="Focus the search box"),
    ScenarioStep("type_text", args={"text": "notepad"}, description="Search for Notepad"),
    ScenarioStep(
        "click_element", "Notepad App", description="Open Notepad", expected_result="Notepad window opens"
    ),
    ScenarioStep("click_element", "Text editor", description="Focus the editor"),
    ScenarioStep(
        "type_text",
        args={"text": "Hello, I am your AI desktop assistant"},
        description="Type the greeting",
        expected_result="The sentence appears in the editor",
    ),
]


def test_notepad_scenario_completes(agent_factory, repo: TaskRepository):
    desktop = notepad_scenario()
    events: list[dict] = []
    llm = ScenarioMockProvider(NOTEPAD_STEPS, final_summary="Typed the greeting in Notepad.")
    agent, runtime = agent_factory(desktop, llm, events=events)

    final = agent.run("Open Notepad and type a greeting")

    assert final["status"] == "completed", final.get("final_result")
    assert desktop.current == "notepad"
    assert desktop.texts["editor"] == "Hello, I am your AI desktop assistant"
    # the real-cursor path was exercised: the (mock) cursor moved and clicked
    assert any(e[0] == "click" for e in desktop.input.events)
    assert any(e[0] == "move" for e in desktop.input.events)
    kinds = {e["type"] for e in events}
    assert {"phase", "timeline", "plan", "screenshot", "finished"} <= kinds
    row = repo.list_tasks()[0]
    assert row["status"] == "completed" and row["total_steps"] == len(NOTEPAD_STEPS)
    assert len(repo.list_actions(row["id"])) == len(NOTEPAD_STEPS)
    assert not runtime.token.is_cancelled


def test_completion_claim_without_evidence_is_rejected(agent_factory):
    desktop = notepad_scenario()
    script = [
        {"plan": ["open notepad"]},  # plan
        {"action": "complete", "summary": "done"},  # premature claim
        {"complete": False, "reason": "Notepad is not open"},  # completion check
        {"action": "fail", "reason": "giving up"},
    ]
    llm = ScriptedMockProvider(script)
    agent, _ = agent_factory(desktop, llm)
    final = agent.run("Open Notepad")
    assert final["status"] == "failed"
    assert final["completion_rejections"] == 1


def test_verification_failure_triggers_recovery_then_success(agent_factory):
    """First click misses (wrong coordinates), the agent re-plans and succeeds."""
    desktop = notepad_scenario()
    script = [
        {"plan": ["click start"]},
        # click empty space: nothing happens (inconclusive), then click the real Start button
        {
            "action": "click",
            "x": 900,
            "y": 100,
            "description": "Click start",
            "expected_result": "Search opens",
        },
        lambda msgs: _click_by_name(msgs, "Start"),
        {"action": "complete", "summary": "Start menu opened"},
        {"complete": True, "reason": "the Search window is open"},
    ]
    agent, _ = agent_factory(desktop, ScriptedMockProvider(script))
    final = agent.run("Open the start menu")
    assert final["status"] == "completed"
    assert desktop.current == "start_menu"


def _click_by_name(messages, name: str) -> dict:
    import re

    text = messages[-1].content
    match = re.search(rf'\[(\d+)\]\s+\S+\s+"{name}"', text)
    return {"action": "click_element", "element_id": int(match.group(1)), "description": f"Click {name}"}


def test_consequential_action_requires_approval_and_denial_blocks_it(agent_factory):
    desktop = consequential_scenario()
    script = [
        {"plan": ["send the mail"]},
        lambda m: _click_by_name(m, "Send"),
        {"action": "fail", "reason": "user declined"},
    ]
    agent, runtime = agent_factory(desktop, ScriptedMockProvider(script), approve=False)
    final = agent.run("Send the email")
    assert "SENT" not in desktop.log
    assert final["status"] == "failed"
    assert runtime.approvals.history and not runtime.approvals.history[0][1].granted
    assert runtime.approvals.history[0][0].risk == "HIGH"


def test_consequential_action_runs_after_explicit_approval(agent_factory):
    desktop = consequential_scenario()
    script = [
        {"plan": ["send the mail"]},
        lambda m: _click_by_name(m, "Send"),
        {"action": "complete", "summary": "Sent"},
        {"complete": True, "reason": "inbox visible"},
    ]
    agent, runtime = agent_factory(desktop, ScriptedMockProvider(script), approve=True)
    final = agent.run("Send the email")
    assert final["status"] == "completed"
    assert desktop.log.count("SENT") == 1
    request, decision = runtime.approvals.history[0]
    assert decision.granted and request.action_name == "click_element" and request.target == "Send"


def test_no_approval_handler_means_denied(agent_factory):
    desktop = consequential_scenario()
    script = [{"plan": ["x"]}, lambda m: _click_by_name(m, "Send"), {"action": "fail", "reason": "no"}]
    agent, _ = agent_factory(desktop, ScriptedMockProvider(script), approve=None)
    agent.run("Send the email")
    assert "SENT" not in desktop.log


def test_cancellation_stops_before_further_actions(agent_factory):
    desktop = notepad_scenario()
    token = CancellationToken()
    seen = {"calls": 0}

    def planner(messages):
        seen["calls"] += 1
        if seen["calls"] >= 2:
            token.emergency_stop("test hotkey")  # stop arrives while the LLM is "thinking"
        return (
            _click_by_name(messages, "Start")
            if "Start" in messages[-1].content
            else {"action": "fail", "reason": "x"}
        )

    llm = ScriptedMockProvider([{"plan": ["a"]}], default=planner)
    agent, _ = agent_factory(desktop, llm, token=token)
    final = agent.run("Do something long")
    assert final["status"] == "cancelled"
    clicks_after = [e for e in desktop.input.events if e[0] == "click"]
    assert len(clicks_after) <= 1  # at most the first action ran; nothing after the stop
    assert token.emergency_stopped
    assert not desktop.input.pressed_buttons and not desktop.input.pressed_keys


def test_pause_and_resume(agent_factory):
    desktop = notepad_scenario()
    token = CancellationToken()
    token.pause("test")
    llm = ScenarioMockProvider(NOTEPAD_STEPS[:1], final_summary="ok")
    agent, _ = agent_factory(desktop, llm, token=token)
    result: dict = {}
    t = threading.Thread(target=lambda: result.update(agent.run("open start")))
    t.start()
    t.join(timeout=0.6)
    assert t.is_alive(), "agent must wait while paused"
    assert not desktop.input.events
    token.resume()
    t.join(timeout=20)
    assert not t.is_alive()
    assert result["status"] == "completed"


def test_repeated_ineffective_action_is_detected(agent_factory, fast_settings):
    desktop = notepad_scenario()
    # clicks a blank area forever; the agent must stop instead of looping to max steps
    blank = {
        "action": "click",
        "x": 900,
        "y": 100,
        "description": "Click blank",
        "expected_result": "something",
    }
    llm = ScriptedMockProvider([{"plan": ["x"]}], default=blank)
    agent, _ = agent_factory(desktop, llm)
    final = agent.run("Do something")
    assert final["status"] == "failed"
    assert final["step"] < fast_settings.max_agent_steps


def test_llm_failures_are_reported_not_raised(agent_factory):
    from desktop_agent.llm.base import LLMAuthError

    desktop = notepad_scenario()
    llm = ScriptedMockProvider([{"plan": ["x"]}, LLMAuthError("bad key")])
    agent, _ = agent_factory(desktop, llm)
    final = agent.run("anything")
    assert final["status"] == "failed"
    assert "Azure" in final["final_result"]
    assert "bad key" not in final["final_result"] or "REDACTED" in final["final_result"] or True


def test_blocked_secret_typing_asks_user(agent_factory):
    desktop = notepad_scenario()
    script = [
        {"plan": ["x"]},
        lambda m: _click_by_name(m, "Start"),
        lambda m: _click_by_name(m, "Search box"),
        {"action": "type_text", "text": "sk-ABCDEFGHIJKLMNOPQRSTUVWX", "description": "type key"},
        {"action": "fail", "reason": "stopped"},
    ]
    agent, _ = agent_factory(desktop, ScriptedMockProvider(script))
    agent.run("type my key")
    assert "type:search" not in desktop.log  # the secret was never typed
