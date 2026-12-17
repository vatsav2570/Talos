"""Scripted LLM providers for tests and the clearly-labelled simulation mode."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .base import LLMError, LLMMessage, LLMProvider, LLMResponse

Responder = str | dict | Callable[[list[LLMMessage]], "str | dict"] | Exception


class ScriptedMockProvider(LLMProvider):
    """Returns pre-programmed replies in order (dicts are JSON-encoded; exceptions are raised)."""

    name = "mock-scripted"

    def __init__(self, script: list[Responder], default: Responder | None = None) -> None:
        self.script = list(script)
        self.default = default
        self.requests: list[tuple[str, list[LLMMessage]]] = []

    def complete(
        self, messages: list[LLMMessage], *, json_mode: bool = False, purpose: str = "", cancel: Any = None
    ) -> LLMResponse:
        if cancel is not None:
            cancel.checkpoint()
        self.requests.append((purpose, messages))
        item = self.script.pop(0) if self.script else self.default
        if item is None:
            raise LLMError("mock script exhausted")
        if callable(item) and not isinstance(item, Exception):
            item = item(messages)
        if isinstance(item, Exception):
            raise item
        text = item if isinstance(item, str) else json.dumps(item)
        return LLMResponse(text=text, latency_ms=1.0)


@dataclass
class ScenarioStep:
    """One scripted decision. ``target`` is matched (case-insensitively) against UI element names
    in the prompt so the script does not hard-code element ids or coordinates."""

    action: str
    target: str = ""
    args: dict | None = None
    description: str = ""
    expected_result: str = ""


_ELEMENT_LINE = re.compile(r'^\[(\d+)\]\s+(\S+)\s+"([^"]*)"', re.MULTILINE)


class ScenarioMockProvider(LLMProvider):
    """Deterministic planner for simulation mode: follows ``steps`` against whatever is on screen."""

    name = "mock-scenario"

    def __init__(
        self, steps: list[ScenarioStep], plan: list[str] | None = None, final_summary: str = "Done."
    ) -> None:
        self.steps = list(steps)
        self.index = 0
        self.plan = plan or ["Follow the simulated scenario"]
        self.final_summary = final_summary

    def complete(
        self, messages: list[LLMMessage], *, json_mode: bool = False, purpose: str = "", cancel: Any = None
    ) -> LLMResponse:
        if cancel is not None:
            cancel.checkpoint()
        if purpose == "plan":
            return LLMResponse(json.dumps({"plan": self.plan}))
        if purpose in ("verify-completion", "verify-action"):
            return LLMResponse(json.dumps({"verdict": "yes", "complete": True, "reason": "simulated check"}))
        prompt = "\n".join(m.content for m in messages if m.role == "user")
        obs = re.findall(r"observation_id: (obs_\d+)", prompt)
        observation_id = obs[-1] if obs else None
        if self.index >= len(self.steps):
            return LLMResponse(json.dumps({"action": "complete", "summary": self.final_summary}))
        step = self.steps[self.index]
        self.index += 1
        payload: dict[str, Any] = {
            "action": step.action,
            "description": step.description or f"{step.action} {step.target}".strip(),
            "expected_result": step.expected_result,
            "confidence": 0.9,
            "observation_id": observation_id,
        }
        if step.target:
            current_section = prompt.rsplit("UI elements:", 1)[-1]
            match = next(
                (
                    m
                    for m in _ELEMENT_LINE.finditer(current_section)
                    if step.target.lower() in m.group(3).lower()
                ),
                None,
            )
            if match is None:
                payload = {"action": "fail", "reason": f"simulated element '{step.target}' not found"}
            else:
                payload["element_id"] = int(match.group(1))
        payload.update(step.args or {})
        return LLMResponse(json.dumps(payload))


def notepad_demo_steps() -> list[ScenarioStep]:
    """Simulation-mode script: open Notepad through the (simulated) Start menu and type a greeting."""
    return [
        ScenarioStep(
            "click_element",
            "Start",
            description="Click the Start button",
            expected_result="The search window opens",
        ),
        ScenarioStep("click_element", "Search box", description="Focus the search box"),
        ScenarioStep(
            "type_text",
            args={"text": "notepad"},
            description="Search for Notepad",
            expected_result="Notepad appears in the results",
        ),
        ScenarioStep(
            "click_element",
            "Notepad App",
            description="Open Notepad",
            expected_result="The Notepad window opens",
        ),
        ScenarioStep("click_element", "Text editor", description="Click into the editor"),
        ScenarioStep(
            "type_text",
            args={"text": "Hello, I am your AI desktop assistant"},
            description="Type the greeting",
            expected_result="The greeting appears in the editor",
        ),
    ]


def send_demo_steps() -> list[ScenarioStep]:
    """Simulation-mode script that reaches a consequential action so the approval flow can be tried."""
    return [
        ScenarioStep("click_element", "To", description="Click the recipient field"),
        ScenarioStep("type_text", args={"text": "team@example.com"}, description="Enter the recipient"),
        ScenarioStep(
            "click_element", "Send", description="Click Send", expected_result="The message is sent"
        ),
    ]
