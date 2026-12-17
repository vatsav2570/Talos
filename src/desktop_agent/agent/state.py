"""LangGraph state (TypedDict) and the small Pydantic models around it.

Screenshots are NOT stored in the state or the database: the state carries observation ids that
reference the in-memory :class:`ObservationStore`.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, TypedDict

from pydantic import BaseModel, Field


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AgentPhase(str, Enum):
    """User-visible phase (maps to the status labels in the UI)."""

    IDLE = "Idle"
    OBSERVING = "Observing"
    PLANNING = "Planning"
    GROUNDING = "Grounding"
    MOVING = "Moving cursor"
    EXECUTING = "Executing"
    VERIFYING = "Verifying"
    WAITING_APPROVAL = "Waiting for approval"
    PAUSED = "Paused"
    COMPLETED = "Completed"
    FAILED = "Failed"


class VerificationResult(BaseModel):
    status: str = "inconclusive"  # verified | failed | inconclusive | not_applicable
    method: str = ""
    detail: str = ""


class ErrorInfo(BaseModel):
    kind: str  # grounding | validation | blocked | execution | verification | llm | repeated | stale | intervention
    message: str
    retryable: bool = True


class ActionRecord(BaseModel):
    step: int
    action: str
    description: str
    target: str = ""
    execution_ok: bool = True
    execution_message: str = ""
    verification: str = "not_applicable"
    verification_detail: str = ""
    state_hash: int = 0
    duration_ms: int = 0
    signature: str = ""  # action+target fingerprint for loop detection


class AgentState(TypedDict, total=False):
    task_id: str
    instruction: str
    current_objective: str
    plan: list[str]
    completed_subtasks: list[str]
    step: int
    llm_calls: int
    started_at: float
    # observation references (no image blobs)
    observation_id: str
    pre_action_observation_id: str
    observation_fresh: bool
    elements_for: str
    screen_width: int
    screen_height: int
    active_app: str
    active_window_title: str
    ui_elements: list[dict[str, Any]]
    visual_summary: str
    # decision pipeline
    pending_action: dict[str, Any] | None
    pending_summary: str
    risk_level: str
    risk_reasons: list[str]
    needs_approval: bool
    approval_status: str  # none | approved | denied | invalidated
    approval_binding: str
    # history
    previous_actions: list[dict[str, Any]]
    last_result: dict[str, Any] | None
    last_verification: dict[str, Any] | None
    feedback: list[str]
    # control
    retry_count: int
    error: dict[str, Any] | None
    pause_status: bool
    cancel_status: bool
    completion_rejections: int
    final_result: str
    status: str
    next_route: str


class PlanModel(BaseModel):
    plan: list[str] = Field(default_factory=list, max_length=12)


def new_state(task_id: str, instruction: str, started_at: float) -> AgentState:
    return AgentState(
        task_id=task_id,
        instruction=instruction,
        current_objective=instruction,
        plan=[],
        completed_subtasks=[],
        step=0,
        llm_calls=0,
        started_at=started_at,
        observation_fresh=False,
        elements_for="",
        ui_elements=[],
        visual_summary="",
        pending_action=None,
        pending_summary="",
        risk_level="LOW",
        risk_reasons=[],
        needs_approval=False,
        approval_status="none",
        approval_binding="",
        previous_actions=[],
        last_result=None,
        last_verification=None,
        feedback=[],
        retry_count=0,
        error=None,
        pause_status=False,
        cancel_status=False,
        completion_rejections=0,
        final_result="",
        status=TaskStatus.RUNNING.value,
        next_route="",
    )
