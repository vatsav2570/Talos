"""Central desktop action executor: the only code path that touches the real mouse/keyboard."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from typing import Protocol

from ..llm.schemas import (
    ActionBase,
    ClickAction,
    ClickElementAction,
    DoubleClickAction,
    DragDropAction,
    HoverAction,
    KeyboardShortcutAction,
    MoveCursorAction,
    PressKeyAction,
    RequestUserInputAction,
    RightClickAction,
    ScrollAction,
    TypeTextAction,
    WaitAction,
    WindowAction,
    ZoomAction,
)
from ..models import Rect
from ..perception.grounding import GroundedTarget
from ..safety.keys import normalize_key
from ..utils.logging import get_logger
from .cancellation import CancellationToken
from .keyboard import KeyboardController
from .mouse import MouseController

log = get_logger("executor")


class OverlayPort(Protocol):
    """What the executor needs from the on-screen overlay (implemented by the Qt UI)."""

    def show_target(self, rect: Rect | None, label: str) -> None: ...
    def clear_target(self) -> None: ...
    def pulse(self, x: int, y: int) -> None: ...
    def set_operation(self, text: str) -> None: ...
    def capture_guard(self) -> AbstractContextManager: ...


class NullOverlay:
    def show_target(self, rect: Rect | None, label: str) -> None:
        pass

    def clear_target(self) -> None:
        pass

    def pulse(self, x: int, y: int) -> None:
        pass

    def set_operation(self, text: str) -> None:
        pass

    def capture_guard(self) -> AbstractContextManager:
        return nullcontext()


@dataclass
class ResolvedAction:
    """An action plus the physical targets the grounding stage resolved for it."""

    action: ActionBase
    target: GroundedTarget | None = None
    end_target: GroundedTarget | None = None
    zoom_region: Rect | None = None
    observation_id: str | None = None


@dataclass
class ExecutionResult:
    ok: bool
    message: str
    duration_ms: int = 0
    data: dict = field(default_factory=dict)


UserInputHandler = Callable[[str, bool], "str | None"]

_SCROLL_SIGN = {"up": 1, "right": 1, "down": -1, "left": -1}


class DesktopActionExecutor:
    def __init__(
        self,
        mouse: MouseController,
        keyboard: KeyboardController,
        windows,
        token: CancellationToken,
        overlay: OverlayPort,
        preview_delay: float = 0.5,
        user_input: UserInputHandler | None = None,
    ) -> None:
        self.mouse, self.keyboard, self.windows = mouse, keyboard, windows
        self.token, self.overlay = token, overlay
        self.preview_delay = preview_delay
        self.user_input = user_input

    # --- preview: highlight and glide the real cursor to the target ----------------
    def preview(self, resolved: ResolvedAction) -> None:
        action, target = resolved.action, resolved.target
        label = action.describe()
        self.overlay.set_operation(label)
        if isinstance(action, DragDropAction):
            if target is not None:
                self.overlay.show_target(target.rect, f"drag from: {target.label}")
                self.mouse.move_to(target.x, target.y)
            self.token.sleep(self.preview_delay)
            return
        if target is None:
            self.token.sleep(min(self.preview_delay, 0.4))
            return
        self.overlay.show_target(target.rect, label)
        self.token.checkpoint()
        self.mouse.move_to(target.x, target.y)
        self.token.sleep(self.preview_delay)

    # --- execution --------------------------------------------------------------------
    def execute(self, resolved: ResolvedAction) -> ExecutionResult:
        started = time.perf_counter()
        action, target = resolved.action, resolved.target
        try:
            self.token.checkpoint()
            message, data = self._dispatch(action, target, resolved)
            ok = True
        except (OSError, ValueError, RuntimeError) as exc:
            log.warning("execution failed: %s", exc)
            message, data, ok = f"{type(exc).__name__}: {exc}", {}, False
        finally:
            self.overlay.clear_target()
        return ExecutionResult(ok, message, int((time.perf_counter() - started) * 1000), data)

    def _ensure_at(self, target: GroundedTarget) -> None:
        if not self.mouse.is_at(target.x, target.y):
            self.mouse.move_to(target.x, target.y)

    def _dispatch(
        self, action: ActionBase, target: GroundedTarget | None, resolved: ResolvedAction
    ) -> tuple[str, dict]:
        if isinstance(
            action,
            ClickElementAction
            | ClickAction
            | DoubleClickAction
            | RightClickAction
            | HoverAction
            | MoveCursorAction,
        ):
            assert target is not None, "pointer action without target"
            self._ensure_at(target)
            kind = {
                ClickAction: "left",
                DoubleClickAction: "double",
                RightClickAction: "right",
                HoverAction: "hover",
                MoveCursorAction: "move",
            }.get(type(action)) or getattr(action, "click_type", "left")
            if kind == "move":
                return f"Cursor moved to ({target.x}, {target.y})", {}
            if kind == "hover":
                self.token.sleep(0.7)
                return f"Hovered over {target.label or 'target'}", {}
            self.overlay.pulse(target.x, target.y)
            if kind == "double":
                self.mouse.click("left", 2)
            elif kind == "right":
                self.mouse.click("right", 1)
            elif kind == "middle":
                self.mouse.click("middle", 1)
            else:
                self.mouse.click("left", 1)
            return f"{kind.capitalize()}-clicked {target.label or 'target'} at ({target.x}, {target.y})", {}

        if isinstance(action, DragDropAction):
            assert target is not None and resolved.end_target is not None
            end = resolved.end_target
            self.overlay.show_target(end.rect, f"drop on: {end.label}")
            self.mouse.drag((target.x, target.y), (end.x, end.y))
            return f"Dragged from ({target.x}, {target.y}) to ({end.x}, {end.y})", {}

        if isinstance(action, ScrollAction):
            if target is not None:
                self.mouse.move_to(target.x, target.y)
            amount = _SCROLL_SIGN[action.direction] * action.amount
            self.mouse.scroll(amount, horizontal=action.direction in ("left", "right"))
            return f"Scrolled {action.direction} by {action.amount}", {}

        if isinstance(action, TypeTextAction):
            method = self.keyboard.type_text(action.text)
            return f"Typed {len(action.text)} characters ({method})", {"method": method}

        if isinstance(action, PressKeyAction):
            key = normalize_key(action.key)
            self.keyboard.press_key(key, action.repeat)
            return f"Pressed {key}" + (f" x{action.repeat}" if action.repeat > 1 else ""), {}

        if isinstance(action, KeyboardShortcutAction):
            keys = [normalize_key(k) for k in action.keys]
            self.keyboard.hotkey(keys)
            return "Pressed " + "+".join(keys), {}

        if isinstance(action, WaitAction):
            self.token.sleep(action.seconds)
            return f"Waited {action.seconds:g}s", {}

        if isinstance(action, WindowAction):
            return self._window_action(action)

        if isinstance(action, ZoomAction):
            return "Zoomed into region", {"zoom_region": resolved.zoom_region}

        if isinstance(action, RequestUserInputAction):
            if self.user_input is None:
                raise RuntimeError("no user-input handler available")
            answer = self.user_input(action.question, action.sensitive)
            if answer is None:
                raise RuntimeError("the user declined to answer")
            if action.sensitive:
                return "The user entered the sensitive value themselves.", {"answer": ""}
            return f"User answered: {answer}", {"answer": answer}

        raise ValueError(f"unsupported action {type(action).__name__}")

    def _window_action(self, action: WindowAction) -> tuple[str, dict]:
        window = self.windows.find_window(action.title_contains, action.process_name)
        if window is None:
            raise RuntimeError(
                f"no window matches title~'{action.title_contains}' process~'{action.process_name}'"
            )
        name = action.action
        if name in ("switch_window", "focus_window"):
            if not self.windows.focus(window.hwnd):
                raise RuntimeError(f"could not bring '{window.title}' to the foreground")
        elif name == "maximize_window":
            self.windows.maximize(window.hwnd)
        elif name == "minimize_window":
            self.windows.minimize(window.hwnd)
        elif name == "restore_window":
            self.windows.restore(window.hwnd)
        elif name == "close_window":
            self.windows.close(window.hwnd)
        return f"{name.replace('_', ' ').capitalize()}: {window.title}", {"hwnd": window.hwnd}
