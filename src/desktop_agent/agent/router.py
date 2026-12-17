"""Conditional-edge routing functions for the LangGraph agent (pure functions of state)."""

from __future__ import annotations

from .state import AgentState, TaskStatus

TERMINAL = {TaskStatus.COMPLETED.value, TaskStatus.FAILED.value, TaskStatus.CANCELLED.value}


def is_terminal(state: AgentState) -> bool:
    return state.get("status") in TERMINAL


def _pending_name(state: AgentState) -> str:
    pending = state.get("pending_action") or {}
    return str(pending.get("action", ""))


def after_initialize(state: AgentState) -> str:
    return "finish_task" if is_terminal(state) else "check_cancellation"


def after_check(state: AgentState) -> str:
    return "finish_task" if is_terminal(state) else "observe_screen"


def after_plan(state: AgentState) -> str:
    if is_terminal(state):
        return "finish_task"
    if state.get("error"):
        return "recover_from_error"
    if _pending_name(state) in {"complete", "fail"}:
        return "verify_action"
    return "ground_action"


def after_ground(state: AgentState) -> str:
    return "recover_from_error" if state.get("error") else "validate_action"


def after_validate(state: AgentState) -> str:
    if state.get("error"):
        return "recover_from_error"
    return "request_approval" if state.get("needs_approval") else "preview_action"


def after_approval(state: AgentState) -> str:
    if state.get("error") or state.get("approval_status") == "denied":
        return "recover_from_error"
    return "preview_action"


def after_preview(state: AgentState) -> str:
    if is_terminal(state):
        return "finish_task"
    if state.get("error"):
        return "recover_from_error"
    if state.get("approval_status") == "invalidated":
        return "request_approval"
    return "execute_action"


def after_execute(state: AgentState) -> str:
    if is_terminal(state):
        return "finish_task"
    return "recover_from_error" if state.get("error") else "observe_result"


def after_verify(state: AgentState) -> str:
    if is_terminal(state):
        return "finish_task"
    return "recover_from_error" if state.get("error") else "evaluate_progress"


def after_evaluate(state: AgentState) -> str:
    if is_terminal(state):
        return "finish_task"
    return "recover_from_error" if state.get("error") else "check_cancellation"


def after_recover(state: AgentState) -> str:
    return "finish_task" if is_terminal(state) else "check_cancellation"
