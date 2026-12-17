"""Structured action decisions returned by the model (Pydantic discriminated union).

The model never produces code: it chooses exactly one of these typed actions per step.
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

CoordSpace = Literal["normalized_1000", "image_pixels", "screen_pixels"]


class ActionBase(BaseModel):
    # Unknown keys (e.g. a stray "reasoning") are ignored rather than trusted or executed.
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    description: str = Field("", max_length=300)
    expected_result: str = Field("", max_length=300)
    confidence: float = Field(0.5, ge=0.0, le=1.0)
    observation_id: str | None = None
    current_objective: str | None = Field(None, max_length=200)
    completed_subtask: str | None = Field(None, max_length=200)

    def describe(self) -> str:
        return self.description or self.default_description()

    def default_description(self) -> str:  # overridden by subclasses
        return str(getattr(self, "action", "action"))


class PointerBase(ActionBase):
    coordinate_space: CoordSpace = "normalized_1000"
    x: float | None = None
    y: float | None = None
    target_description: str | None = Field(None, max_length=200)

    @model_validator(mode="after")
    def _needs_target(self) -> PointerBase:
        has_point = self.x is not None and self.y is not None
        if not has_point and not self.target_description:
            raise ValueError("provide x and y, or a target_description for the vision grounder")
        return self


class ClickElementAction(ActionBase):
    action: Literal["click_element"]
    element_id: int
    click_type: Literal["left", "double", "right", "middle", "hover"] = "left"

    def default_description(self) -> str:
        return f"{self.click_type} click element {self.element_id}"


class ClickAction(PointerBase):
    action: Literal["click"]

    def default_description(self) -> str:
        return "Click"


class DoubleClickAction(PointerBase):
    action: Literal["double_click"]


class RightClickAction(PointerBase):
    action: Literal["right_click"]


class HoverAction(PointerBase):
    action: Literal["hover"]


class MoveCursorAction(PointerBase):
    action: Literal["move_cursor"]


class DragDropAction(ActionBase):
    action: Literal["drag_and_drop"]
    coordinate_space: CoordSpace = "normalized_1000"
    from_element_id: int | None = None
    to_element_id: int | None = None
    from_x: float | None = None
    from_y: float | None = None
    to_x: float | None = None
    to_y: float | None = None

    @model_validator(mode="after")
    def _endpoints(self) -> DragDropAction:
        start = self.from_element_id is not None or (self.from_x is not None and self.from_y is not None)
        end = self.to_element_id is not None or (self.to_x is not None and self.to_y is not None)
        if not (start and end):
            raise ValueError("drag_and_drop needs a start and an end (element ids or coordinates)")
        return self


class ScrollAction(ActionBase):
    action: Literal["scroll"]
    direction: Literal["up", "down", "left", "right"]
    amount: int = Field(3, ge=1, le=30)
    element_id: int | None = None
    coordinate_space: CoordSpace = "normalized_1000"
    x: float | None = None
    y: float | None = None


class TypeTextAction(ActionBase):
    action: Literal["type_text"]
    text: str = Field(..., min_length=1, max_length=2000)

    def default_description(self) -> str:
        return f"Type {len(self.text)} characters"


class PressKeyAction(ActionBase):
    action: Literal["press_key"]
    key: str = Field(..., min_length=1, max_length=20)
    repeat: int = Field(1, ge=1, le=20)


class KeyboardShortcutAction(ActionBase):
    action: Literal["keyboard_shortcut"]
    keys: list[str] = Field(..., min_length=2, max_length=4)


class WaitAction(ActionBase):
    action: Literal["wait"]
    seconds: float = Field(1.0, ge=0.1, le=30)


class WindowAction(ActionBase):
    action: Literal[
        "switch_window",
        "focus_window",
        "maximize_window",
        "minimize_window",
        "restore_window",
        "close_window",
    ]
    title_contains: str = Field("", max_length=200)
    process_name: str = Field("", max_length=100)

    @model_validator(mode="after")
    def _selector(self) -> WindowAction:
        if not (self.title_contains or self.process_name):
            raise ValueError("window actions need title_contains or process_name")
        return self


class ZoomAction(ActionBase):
    """Re-observe a sub-region at full resolution (helps with small text and controls)."""

    action: Literal["zoom"]
    x1: float = Field(..., ge=0, le=1000)
    y1: float = Field(..., ge=0, le=1000)
    x2: float = Field(..., ge=0, le=1000)
    y2: float = Field(..., ge=0, le=1000)

    @model_validator(mode="after")
    def _ordered(self) -> ZoomAction:
        if self.x2 - self.x1 < 20 or self.y2 - self.y1 < 20:
            raise ValueError("zoom region is too small")
        return self


class RequestUserInputAction(ActionBase):
    action: Literal["request_user_input"]
    question: str = Field(..., min_length=1, max_length=500)
    sensitive: bool = False  # True => the user must type a secret themselves


class CompleteAction(ActionBase):
    action: Literal["complete"]
    summary_text: str = Field("", alias="summary", max_length=1000)

    model_config = ConfigDict(extra="ignore", populate_by_name=True, str_strip_whitespace=True)


class FailAction(ActionBase):
    action: Literal["fail"]
    reason: str = Field(..., min_length=1, max_length=1000)


AgentAction = Annotated[
    Union[  # noqa: UP007 - discriminated unions need typing.Union at runtime
        ClickElementAction,
        ClickAction,
        DoubleClickAction,
        RightClickAction,
        HoverAction,
        MoveCursorAction,
        DragDropAction,
        ScrollAction,
        TypeTextAction,
        PressKeyAction,
        KeyboardShortcutAction,
        WaitAction,
        WindowAction,
        ZoomAction,
        RequestUserInputAction,
        CompleteAction,
        FailAction,
    ],
    Field(discriminator="action"),
]

ACTION_ADAPTER: TypeAdapter = TypeAdapter(AgentAction)

POINTER_ACTIONS = (ClickAction, DoubleClickAction, RightClickAction, HoverAction, MoveCursorAction)
WINDOW_ACTIONS = (
    "switch_window",
    "focus_window",
    "maximize_window",
    "minimize_window",
    "restore_window",
    "close_window",
)
TERMINAL_ACTIONS = ("complete", "fail")
# Actions that depend on what is currently visible and therefore need a fresh observation.
SCREEN_DEPENDENT = (ClickElementAction, DragDropAction, ScrollAction, ZoomAction, *POINTER_ACTIONS)


def parse_action(data: object) -> AgentAction:
    """Validate an untrusted dict into exactly one supported action (raises ValidationError)."""
    return ACTION_ADAPTER.validate_python(data)


def action_json_schema() -> dict:
    return ACTION_ADAPTER.json_schema()


def action_name(action: ActionBase) -> str:
    return str(getattr(action, "action", "unknown"))
