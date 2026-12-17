"""Structural validation of an action *before* grounding/execution."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ..llm.schemas import (
    SCREEN_DEPENDENT,
    ActionBase,
    ClickElementAction,
    DragDropAction,
    KeyboardShortcutAction,
    PointerBase,
    PressKeyAction,
    ScrollAction,
    TypeTextAction,
    WaitAction,
    ZoomAction,
)
from ..models import Rect, UIElement, WindowInfo
from ..perception.screenshot import Observation, ObservationStore
from .keys import is_allowed_key, is_blocked_shortcut

MAX_OBSERVATION_AGE_SECONDS = 180.0
MAX_TEXT_LENGTH = 2000


class ActionRejected(Exception):
    def __init__(self, kind: Literal["stale_observation", "invalid", "unsupported", "blocked"], message: str):
        super().__init__(message)
        self.kind = kind


@dataclass
class ValidationContext:
    store: ObservationStore
    screen: Rect
    current_window: WindowInfo | None
    elements: list[UIElement]


def _in_range(space: str, x: float, y: float, screen: Rect) -> str | None:
    if space == "normalized_1000":
        if not (0 <= x <= 1000 and 0 <= y <= 1000):
            return f"normalized coordinates ({x}, {y}) must be within 0..1000"
    elif space == "screen_pixels":
        if not screen.contains(x, y):
            return f"screen point ({x}, {y}) is outside the primary monitor {screen.as_tuple()}"
    elif space == "image_pixels":
        if x < 0 or y < 0:
            return "image coordinates cannot be negative"
    return None


class ActionValidator:
    def __init__(self, max_observation_age: float = MAX_OBSERVATION_AGE_SECONDS) -> None:
        self.max_observation_age = max_observation_age

    def validate(self, action: ActionBase, ctx: ValidationContext) -> Observation | None:
        """Raise :class:`ActionRejected` if the action must not run. Returns the observation used."""
        observation: Observation | None = None
        if isinstance(action, SCREEN_DEPENDENT):
            observation = self._check_observation(action, ctx)
        self._check_arguments(action, ctx, observation)
        return observation

    # --- observation freshness & window identity ----------------------------------
    def _check_observation(self, action: ActionBase, ctx: ValidationContext) -> Observation:
        latest = ctx.store.latest()
        if latest is None:
            raise ActionRejected("stale_observation", "no observation exists yet")
        claimed = action.observation_id
        if claimed and claimed != latest.observation_id:
            raise ActionRejected(
                "stale_observation",
                f"action refers to {claimed} but the latest observation is {latest.observation_id}",
            )
        if latest.age > self.max_observation_age:
            raise ActionRejected("stale_observation", f"observation is {latest.age:.0f}s old")
        current = ctx.current_window
        seen = latest.active_window
        if seen and current and seen.hwnd != current.hwnd:
            raise ActionRejected(
                "stale_observation",
                f"the active window changed from '{seen.title}' to '{current.title}' since the observation",
            )
        return latest

    # --- per-action argument checks ---------------------------------------------------
    def _check_arguments(self, action: ActionBase, ctx: ValidationContext, obs: Observation | None) -> None:
        screen = ctx.screen
        if isinstance(action, PointerBase):
            if action.x is not None and action.y is not None:
                problem = _in_range(action.coordinate_space, action.x, action.y, screen)
                if problem:
                    raise ActionRejected("invalid", problem)
        elif isinstance(action, ClickElementAction):
            if not any(e.element_id == action.element_id for e in ctx.elements):
                raise ActionRejected(
                    "invalid", f"element {action.element_id} is not in the current element list"
                )
        elif isinstance(action, DragDropAction):
            for x, y in ((action.from_x, action.from_y), (action.to_x, action.to_y)):
                if x is not None and y is not None:
                    problem = _in_range(action.coordinate_space, x, y, screen)
                    if problem:
                        raise ActionRejected("invalid", problem)
            for element_id in (action.from_element_id, action.to_element_id):
                if element_id is not None and not any(e.element_id == element_id for e in ctx.elements):
                    raise ActionRejected(
                        "invalid", f"element {element_id} is not in the current element list"
                    )
        elif isinstance(action, ScrollAction):
            if action.element_id is not None and not any(
                e.element_id == action.element_id for e in ctx.elements
            ):
                raise ActionRejected(
                    "invalid", f"element {action.element_id} is not in the current element list"
                )
            if action.x is not None and action.y is not None:
                problem = _in_range(action.coordinate_space, action.x, action.y, screen)
                if problem:
                    raise ActionRejected("invalid", problem)
        elif isinstance(action, TypeTextAction):
            if len(action.text) > MAX_TEXT_LENGTH:
                raise ActionRejected("invalid", f"text longer than {MAX_TEXT_LENGTH} characters")
            if any(ord(c) < 32 and c not in "\n\t\r" for c in action.text):
                raise ActionRejected("invalid", "text contains control characters")
        elif isinstance(action, PressKeyAction):
            if not is_allowed_key(action.key):
                raise ActionRejected("unsupported", f"key '{action.key}' is not supported")
            if is_blocked_shortcut([action.key]):
                raise ActionRejected("blocked", f"key '{action.key}' is not permitted")
        elif isinstance(action, KeyboardShortcutAction):
            bad = [k for k in action.keys if not is_allowed_key(k)]
            if bad:
                raise ActionRejected("unsupported", f"unsupported key(s): {', '.join(bad)}")
            if is_blocked_shortcut(action.keys):
                raise ActionRejected(
                    "blocked", f"shortcut {'+'.join(action.keys)} is not permitted for the agent"
                )
        elif isinstance(action, WaitAction) or isinstance(action, ZoomAction):
            return
