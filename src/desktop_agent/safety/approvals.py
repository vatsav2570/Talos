"""Human approval for consequential actions, cryptographically bound to the exact target."""

from __future__ import annotations

import hashlib
import itertools
import json
from collections.abc import Callable
from dataclasses import dataclass, field

from ..llm.schemas import ActionBase
from ..models import UIElement, WindowInfo
from ..utils.logging import get_logger

log = get_logger("approvals")

_ids = itertools.count(1)


@dataclass(frozen=True)
class ApprovalRequest:
    request_id: str
    action_name: str
    description: str
    target: str
    window: str
    risk: str
    reasons: tuple[str, ...]
    details: dict = field(default_factory=dict)
    binding: str = ""
    kind: str = "action"  # action | user_input


@dataclass(frozen=True)
class ApprovalDecision:
    granted: bool
    binding: str
    note: str = ""
    answer: str = ""  # for user_input requests


ApprovalHandler = Callable[[ApprovalRequest], ApprovalDecision]


def compute_binding(
    action: ActionBase,
    target: UIElement | None,
    point: tuple[int, int] | None,
    window: WindowInfo | None,
    observation_id: str | None,
) -> str:
    """Digest of everything the user approved. Any change to it invalidates the approval."""
    payload = {
        "action": action.model_dump(
            mode="json", exclude={"confidence", "completed_subtask", "current_objective"}
        ),
        "target": (
            {
                "id": target.element_id,
                "name": target.name,
                "type": target.control_type,
                "bounds": target.bounds.as_tuple(),
            }
            if target
            else None
        ),
        "point": list(point) if point else None,
        "window": {"hwnd": window.hwnd, "title": window.title, "process": window.process_name}
        if window
        else None,
        "observation": observation_id,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


class ApprovalManager:
    """Never approves on the model's behalf: without a handler every request is denied."""

    def __init__(self, handler: ApprovalHandler | None = None) -> None:
        self.handler = handler
        self.history: list[tuple[ApprovalRequest, ApprovalDecision]] = []

    @staticmethod
    def new_id() -> str:
        return f"appr_{next(_ids):04d}"

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        if self.handler is None:
            decision = ApprovalDecision(False, request.binding, "no approval handler available; denied")
        else:
            try:
                decision = self.handler(request)
            except Exception:  # noqa: BLE001 - failing closed is the safe default
                log.exception("approval handler failed; denying")
                decision = ApprovalDecision(False, request.binding, "approval handler error; denied")
        log.info("approval %s -> %s", request.request_id, "GRANTED" if decision.granted else "DENIED")
        self.history.append((request, decision))
        return decision

    @staticmethod
    def still_valid(decision: ApprovalDecision, current_binding: str) -> bool:
        """An approval only covers the exact action/target/window it was granted for."""
        return decision.granted and decision.binding == current_binding
