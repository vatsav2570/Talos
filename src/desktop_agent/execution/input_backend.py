"""Low-level input backends.

``PyAutoGUIBackend`` drives the *real* mouse and keyboard. ``MockInputBackend`` only records
events and is what every automated test and the simulation mode use.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol


class InputBackend(Protocol):
    def size(self) -> tuple[int, int]: ...
    def position(self) -> tuple[int, int]: ...
    def move_to(self, x: int, y: int) -> None: ...
    def click(self, button: str = "left", clicks: int = 1) -> None: ...
    def mouse_down(self, button: str = "left") -> None: ...
    def mouse_up(self, button: str = "left") -> None: ...
    def scroll(self, amount: int) -> None: ...
    def hscroll(self, amount: int) -> None: ...
    def write(self, text: str, interval: float = 0.0) -> None: ...
    def press(self, key: str) -> None: ...
    def key_down(self, key: str) -> None: ...
    def key_up(self, key: str) -> None: ...
    def hotkey(self, *keys: str) -> None: ...


class PyAutoGUIBackend:
    """Thin wrapper over PyAutoGUI (real cursor, real keystrokes)."""

    def __init__(self) -> None:
        import pyautogui

        pyautogui.FAILSAFE = True  # slam the cursor into a corner to abort
        pyautogui.PAUSE = 0
        self._pg = pyautogui

    def size(self) -> tuple[int, int]:
        s = self._pg.size()
        return int(s.width), int(s.height)

    def position(self) -> tuple[int, int]:
        p = self._pg.position()
        return int(p.x), int(p.y)

    def move_to(self, x: int, y: int) -> None:
        self._pg.moveTo(x, y, duration=0, _pause=False)

    def click(self, button: str = "left", clicks: int = 1) -> None:
        self._pg.click(button=button, clicks=clicks, interval=0.06, _pause=False)

    def mouse_down(self, button: str = "left") -> None:
        self._pg.mouseDown(button=button, _pause=False)

    def mouse_up(self, button: str = "left") -> None:
        self._pg.mouseUp(button=button, _pause=False)

    def scroll(self, amount: int) -> None:
        self._pg.scroll(amount, _pause=False)

    def hscroll(self, amount: int) -> None:
        self._pg.hscroll(amount, _pause=False)

    def write(self, text: str, interval: float = 0.0) -> None:
        self._pg.write(text, interval=interval, _pause=False)

    def press(self, key: str) -> None:
        self._pg.press(key, _pause=False)

    def key_down(self, key: str) -> None:
        self._pg.keyDown(key, _pause=False)

    def key_up(self, key: str) -> None:
        self._pg.keyUp(key, _pause=False)

    def hotkey(self, *keys: str) -> None:
        self._pg.hotkey(*keys, interval=0.05, _pause=False)


class MockInputBackend:
    """Records events; never touches the real desktop."""

    def __init__(
        self, width: int = 1920, height: int = 1080, listener: Callable[[tuple], None] | None = None
    ):
        self.width, self.height = width, height
        self.pos = (width // 2, height // 2)
        self.events: list[tuple] = []
        self.pressed_buttons: set[str] = set()
        self.pressed_keys: set[str] = set()
        self.listener = listener

    def _emit(self, *event: object) -> None:
        self.events.append(event)
        if self.listener:
            self.listener(event)

    def size(self) -> tuple[int, int]:
        return self.width, self.height

    def position(self) -> tuple[int, int]:
        return self.pos

    def move_to(self, x: int, y: int) -> None:
        self.pos = (x, y)
        self._emit("move", x, y)

    def click(self, button: str = "left", clicks: int = 1) -> None:
        self._emit("click", button, clicks, self.pos)

    def mouse_down(self, button: str = "left") -> None:
        self.pressed_buttons.add(button)
        self._emit("mouse_down", button)

    def mouse_up(self, button: str = "left") -> None:
        self.pressed_buttons.discard(button)
        self._emit("mouse_up", button)

    def scroll(self, amount: int) -> None:
        self._emit("scroll", amount)

    def hscroll(self, amount: int) -> None:
        self._emit("hscroll", amount)

    def write(self, text: str, interval: float = 0.0) -> None:
        self._emit("write", text)

    def press(self, key: str) -> None:
        self._emit("press", key)

    def key_down(self, key: str) -> None:
        self.pressed_keys.add(key)
        self._emit("key_down", key)

    def key_up(self, key: str) -> None:
        self.pressed_keys.discard(key)
        self._emit("key_up", key)

    def hotkey(self, *keys: str) -> None:
        self._emit("hotkey", *keys)
