"""The desktop tool set. Every state-changing tool runs the full safety pipeline."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, create_model

from ..llm import schemas as S
from ..models import Rect
from ..perception.grounding import GroundingEngine
from ..runtime import DesktopRuntime
from .models import ToolResult, ToolSpec
from .registry import ToolRegistry


def _args_model(action_cls: type[S.ActionBase], name: str) -> type[BaseModel]:
    """Tool input model = the action model without its discriminator and bookkeeping fields."""
    skip = {"action", "confidence", "current_objective", "completed_subtask"}
    fields = {n: (f.annotation, f) for n, f in action_cls.model_fields.items() if n not in skip}
    return create_model(f"{name}_args", **fields)  # type: ignore[call-overload]


class Empty(BaseModel):
    pass


class FindElementArgs(BaseModel):
    query: str = Field(..., min_length=1, max_length=200)
    control_type: str | None = None
    refresh: bool = False


class ElementsArgs(BaseModel):
    max_elements: int = Field(80, ge=1, le=300)
    refresh: bool = True


class CaptureArgs(BaseModel):
    max_side: int = Field(1280, ge=320, le=4096)


def build_registry(runtime: DesktopRuntime) -> ToolRegistry:
    registry = ToolRegistry()
    rt = runtime

    def latest_with_elements(refresh: bool):
        obs = rt.store.latest()
        if refresh or obs is None or not obs.elements:
            obs = rt.observe()
            rt.discover_elements(obs)
        return obs

    # ---- observation tools ---------------------------------------------------------------
    def capture_screen(args: CaptureArgs) -> ToolResult:
        obs = rt.observe()
        rt.discover_elements(obs)
        image, mapper = obs.model_image(args.max_side)
        return ToolResult(
            ok=True,
            message=f"Captured {obs.observation_id}: {obs.region.width}x{obs.region.height} screen pixels, sent as "
            f"{image.width}x{image.height}. Coordinates 0..1000 are relative to this image.",
            data={
                "observation_id": obs.observation_id,
                "screen": obs.screen.model_dump(),
                "image_size": [image.width, image.height],
                "element_count": len(obs.elements),
                "active_window": obs.active_window.short() if obs.active_window else None,
            },
            image=image,
        )

    def capture_active_window(args: CaptureArgs) -> ToolResult:
        obs = rt.observer.capture_active_window()
        rt.discover_elements(obs)
        image, _ = obs.model_image(args.max_side)
        return ToolResult(
            ok=True,
            message=f"Captured active window as {obs.observation_id}",
            data={"observation_id": obs.observation_id, "region": obs.region.model_dump()},
            image=image,
        )

    def get_screen_size(_: Empty) -> ToolResult:
        r = rt.observer.screen_rect()
        return ToolResult(
            ok=True,
            message=f"{r.width}x{r.height}",
            data={"width": r.width, "height": r.height, "origin": [r.left, r.top]},
        )

    def get_cursor_position(_: Empty) -> ToolResult:
        x, y = rt.backend.cursor_provider()
        return ToolResult(ok=True, message=f"({x}, {y})", data={"x": x, "y": y})

    def get_active_window(_: Empty) -> ToolResult:
        w = rt.backend.windows.active_window()
        if w is None:
            return ToolResult(ok=False, message="no active window")
        return ToolResult(ok=True, message=w.short(), data={"window": w.model_dump()})

    def list_open_windows(_: Empty) -> ToolResult:
        windows = rt.backend.windows.list_windows()
        return ToolResult(
            ok=True, message=f"{len(windows)} windows", data={"windows": [w.model_dump() for w in windows]}
        )

    def get_ui_elements(args: ElementsArgs) -> ToolResult:
        obs = latest_with_elements(args.refresh)
        elements = obs.elements[: args.max_elements]
        return ToolResult(
            ok=True,
            message=f"{len(elements)} elements in {obs.observation_id}",
            data={"observation_id": obs.observation_id, "elements": [e.model_dump() for e in elements]},
        )

    def find_ui_element(args: FindElementArgs) -> ToolResult:
        obs = latest_with_elements(args.refresh)
        matches = GroundingEngine.find_elements(obs.elements, args.query, args.control_type)
        return ToolResult(
            ok=bool(matches),
            message=f"{len(matches)} match(es) for '{args.query}'",
            data={
                "observation_id": obs.observation_id,
                "matches": [{"score": round(s, 2), **e.model_dump()} for e, s in matches],
            },
        )

    for name, fn, args_cls, desc in [
        (
            "capture_screen",
            capture_screen,
            CaptureArgs,
            "Capture the primary monitor; returns an observation id, a screenshot and discovers UI elements.",
        ),
        ("capture_active_window", capture_active_window, CaptureArgs, "Capture only the active window."),
        ("get_screen_size", get_screen_size, Empty, "Primary monitor size in physical pixels."),
        ("get_cursor_position", get_cursor_position, Empty, "Current mouse position in physical pixels."),
        (
            "get_active_window",
            get_active_window,
            Empty,
            "Title, process and bounds of the foreground window.",
        ),
        ("list_open_windows", list_open_windows, Empty, "List visible top-level windows."),
        (
            "get_ui_elements",
            get_ui_elements,
            ElementsArgs,
            "List UI Automation elements of the active window (ids usable with click_element).",
        ),
        (
            "find_ui_element",
            find_ui_element,
            FindElementArgs,
            "Fuzzy-find a UI element by name or automation id.",
        ),
    ]:
        registry.register(ToolSpec(name, desc, args_cls, fn, category="observation", mutating=False))

    # ---- state-changing tools (full safety pipeline) --------------------------------------
    def action_tool(
        action_cls: type[S.ActionBase],
        name: str,
        description: str,
        category: str,
        action_name: str | None = None,
    ):
        args_cls = _args_model(action_cls, name)
        action_literal = action_name or name

        def handler(args: BaseModel) -> ToolResult:
            payload = {"action": action_literal, **args.model_dump(exclude_none=True)}
            action = S.parse_action(payload)
            outcome = rt.run_action(action, getattr(args, "observation_id", None))
            data = {"stage": outcome.stage}
            if outcome.assessment and outcome.assessment.reasons:
                data["risk"] = outcome.assessment.level.name
                data["risk_reasons"] = outcome.assessment.reasons
            return ToolResult(ok=outcome.ok, message=outcome.message, data=data)

        registry.register(ToolSpec(name, description, args_cls, handler, category=category))

    action_tool(
        S.ClickAction,
        "click",
        "Left-click at a coordinate (normalized 0..1000 of an observation, or screen pixels). Moves the real cursor.",
        "mouse",
    )
    action_tool(S.DoubleClickAction, "double_click", "Double-click at a coordinate.", "mouse")
    action_tool(S.RightClickAction, "right_click", "Right-click at a coordinate.", "mouse")
    action_tool(S.HoverAction, "hover", "Move the real cursor to a point and hover.", "mouse")
    action_tool(
        S.MoveCursorAction,
        "move_cursor",
        "Smoothly move the real cursor to a point without clicking.",
        "mouse",
    )
    action_tool(
        S.ClickElementAction,
        "click_element",
        "Click a discovered UI element by id (preferred over raw coordinates).",
        "mouse",
    )
    action_tool(S.DragDropAction, "drag_and_drop", "Drag from one point/element to another.", "mouse")
    action_tool(S.ScrollAction, "scroll", "Scroll vertically or horizontally.", "mouse")
    action_tool(
        S.TypeTextAction, "type_text", "Type text (Unicode-safe) into the focused control.", "keyboard"
    )
    action_tool(S.PressKeyAction, "press_key", "Press a single allowed key.", "keyboard")
    action_tool(
        S.KeyboardShortcutAction,
        "keyboard_shortcut",
        "Press an allowed key combination, e.g. ['ctrl','s'].",
        "keyboard",
    )
    for window_action in S.WINDOW_ACTIONS:
        action_tool(
            S.WindowAction,
            window_action,
            f"{window_action.replace('_', ' ').capitalize()} the window matching a title/process.",
            "window",
            window_action,
        )
    action_tool(S.WaitAction, "wait", "Wait (cancellable) for a number of seconds.", "utility")
    action_tool(
        S.RequestUserInputAction,
        "request_user_input",
        "Ask the user a question (or hand over a sensitive entry).",
        "utility",
    )

    def report_complete(args: BaseModel) -> ToolResult:
        return ToolResult(ok=True, message=args.summary, data={"outcome": "complete"}, terminal=True)  # type: ignore[attr-defined]

    def report_failure(args: BaseModel) -> ToolResult:
        return ToolResult(ok=False, message=args.reason, data={"outcome": "failed"}, terminal=True)  # type: ignore[attr-defined]

    summary_args = create_model("report_task_complete_args", summary=(str, Field(..., max_length=1000)))
    reason_args = create_model("report_task_failure_args", reason=(str, Field(..., max_length=1000)))
    registry.register(
        ToolSpec(
            "report_task_complete",
            "Report that the task is complete with a summary.",
            summary_args,
            report_complete,
            "utility",
            False,
        )
    )
    registry.register(
        ToolSpec(
            "report_task_failure",
            "Report that the task cannot be completed.",
            reason_args,
            report_failure,
            "utility",
            False,
        )
    )
    return registry


# keep names importable for type checkers / docs
__all__ = ["build_registry", "Rect", "Literal"]
