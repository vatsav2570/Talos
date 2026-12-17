"""A simulated desktop for tests and the clearly labelled *simulation mode*.

Nothing here touches the real screen, mouse or keyboard. It renders synthetic screenshots, exposes
synthetic UI Automation elements and reacts to simulated clicks/keystrokes through a small state
machine, so the whole agent stack can be exercised without Windows GUI access or Azure credentials.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from PIL import Image, ImageDraw

from ..backend import DesktopBackend
from ..models import Rect, UIElement, WindowInfo
from .clipboard import MemoryClipboard
from .input_backend import MockInputBackend

SCREEN_W, SCREEN_H = 1280, 720


@dataclass
class MockElement:
    name: str
    control_type: str
    rect: tuple[int, int, int, int]  # x, y, width, height
    goto: str | None = None  # screen to switch to when clicked
    editable: bool = False
    key: str = ""  # text-storage key for editable elements
    password: bool = False
    enabled: bool = True
    visible: Callable[[MockDesktop], bool] | None = None
    on_click: Callable[[MockDesktop], None] | None = None


@dataclass
class MockScreen:
    title: str
    process: str
    hwnd: int
    elements: list[MockElement] = field(default_factory=list)
    on_enter: Callable[[MockDesktop], str | None] | None = None
    color: tuple[int, int, int] = (32, 36, 48)


class MockDesktop:
    def __init__(
        self, screens: dict[str, MockScreen], start: str, width: int = SCREEN_W, height: int = SCREEN_H
    ):
        self.screens = screens
        self.current = start
        self.width, self.height = width, height
        self.texts: dict[str, str] = {}
        self.focus: MockElement | None = None
        self.log: list[str] = []
        self.input = MockInputBackend(width, height, listener=self._on_input)
        self.clipboard = MemoryClipboard()
        self.windows = _MockWindows(self)
        self.uia = _MockUIA(self)
        self.capturer = _MockCapturer(self)

    # --- state machine -----------------------------------------------------------------
    @property
    def screen(self) -> MockScreen:
        return self.screens[self.current]

    def visible_elements(self) -> list[MockElement]:
        return [e for e in self.screen.elements if e.visible is None or e.visible(self)]

    def _on_input(self, event: tuple) -> None:
        kind = event[0]
        if kind == "click":
            self._handle_click(*self.input.pos)
        elif kind == "write":
            self._type(event[1])
        elif kind == "press":
            self._press(event[1])
        elif kind == "hotkey" and event[1:] == ("ctrl", "v"):
            self._type(self.clipboard.get_text() or "")

    def _handle_click(self, x: int, y: int) -> None:
        for element in reversed(self.visible_elements()):
            ex, ey, ew, eh = element.rect
            if ex <= x < ex + ew and ey <= y < ey + eh and element.enabled:
                self.log.append(f"click:{element.name}")
                self.focus = element if element.editable else None
                if element.on_click:
                    element.on_click(self)
                if element.goto:
                    self.current = element.goto
                    self.focus = None
                return
        self.log.append(f"click:nothing@{x},{y}")
        self.focus = None

    def _type(self, text: str) -> None:
        if self.focus is not None and self.focus.editable:
            self.texts[self.focus.key] = self.texts.get(self.focus.key, "") + text
            self.log.append(f"type:{self.focus.key}")
        else:
            self.log.append("type:nowhere")

    def _press(self, key: str) -> None:
        if key == "enter" and self.screen.on_enter:
            target = self.screen.on_enter(self)
            if target:
                self.current = target
                self.focus = None
        elif key == "backspace" and self.focus is not None:
            self.texts[self.focus.key] = self.texts.get(self.focus.key, "")[:-1]

    def backend(self) -> DesktopBackend:
        return DesktopBackend(
            capturer=self.capturer,
            input=self.input,
            windows=self.windows,
            uia=self.uia,
            clipboard=self.clipboard,
            cursor_provider=self.input.position,
            simulated=True,
        )


class _MockCapturer:
    def __init__(self, desktop: MockDesktop) -> None:
        self.d = desktop

    def screen_rect(self) -> Rect:
        return Rect(left=0, top=0, right=self.d.width, bottom=self.d.height)

    def grab(self, region: Rect | None = None) -> Image.Image:
        d = self.d
        img = Image.new("RGB", (d.width, d.height), d.screen.color)
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, d.width, 28], fill=(60, 64, 80))
        draw.text((10, 8), f"SIMULATED - {d.screen.title}", fill=(255, 255, 255))
        for element in d.visible_elements():
            x, y, w, h = element.rect
            draw.rectangle([x, y, x + w, y + h], outline=(120, 170, 255), fill=(52, 58, 76))
            label = d.texts.get(element.key, "") if element.editable else element.name
            draw.text((x + 6, y + 6), (label or element.name)[:60], fill=(235, 235, 235))
        draw.ellipse(
            [d.input.pos[0] - 4, d.input.pos[1] - 4, d.input.pos[0] + 4, d.input.pos[1] + 4],
            fill=(255, 80, 80),
        )
        if region is not None:
            clipped = region.intersection(self.screen_rect())
            if clipped is None:
                raise ValueError("region outside the simulated screen")
            return img.crop(clipped.as_tuple())
        return img


class _MockWindows:
    def __init__(self, desktop: MockDesktop) -> None:
        self.d = desktop

    def _info(self, screen: MockScreen, foreground: bool) -> WindowInfo:
        return WindowInfo(
            hwnd=screen.hwnd,
            title=screen.title,
            process_name=screen.process,
            pid=screen.hwnd,
            bounds=Rect(left=0, top=0, right=self.d.width, bottom=self.d.height),
            foreground=foreground,
        )

    def active_window(self) -> WindowInfo | None:
        return self._info(self.d.screen, True)

    def list_windows(self) -> list[WindowInfo]:
        return [self._info(s, s is self.d.screen) for s in self.d.screens.values()]

    def find_window(self, title_contains: str = "", process_name: str = "") -> WindowInfo | None:
        for info in self.list_windows():
            if (
                title_contains.lower() in info.title.lower()
                and process_name.lower() in info.process_name.lower()
            ):
                return info
        return None

    def focus(self, hwnd: int) -> bool:
        for name, screen in self.d.screens.items():
            if screen.hwnd == hwnd:
                self.d.current = name
                return True
        return False

    def maximize(self, hwnd: int) -> None: ...
    def minimize(self, hwnd: int) -> None: ...
    def restore(self, hwnd: int) -> None: ...

    def close(self, hwnd: int) -> None:
        self.d.log.append(f"close:{hwnd}")


class _MockUIA:
    def __init__(self, desktop: MockDesktop) -> None:
        self.d = desktop

    def get_elements(
        self, hwnd: int | None, include_taskbar: bool = True, max_elements: int = 220
    ) -> list[UIElement]:
        out: list[UIElement] = []
        for i, e in enumerate(self.d.visible_elements(), start=1):
            x, y, w, h = e.rect
            value = self.d.texts.get(e.key) if e.editable and not e.password else None
            out.append(
                UIElement(
                    element_id=i,
                    name=e.name,
                    control_type=e.control_type,
                    bounds=Rect(left=x, top=y, right=x + w, bottom=y + h),
                    enabled=e.enabled,
                    window_handle=self.d.screen.hwnd,
                    value=value or None,
                    is_password=e.password,
                )
            )
        return out[:max_elements]


# --- ready-made scenarios -------------------------------------------------------------------------
def notepad_scenario() -> MockDesktop:
    """Start menu -> search 'notepad' -> open Notepad -> type into the editor."""

    def results_visible(d: MockDesktop) -> bool:
        return "notepad" in d.texts.get("search", "").lower()

    screens = {
        "desktop": MockScreen(
            "Program Manager",
            "explorer.exe",
            100,
            [
                MockElement("Start", "Button", (10, 680, 60, 36), goto="start_menu"),
                MockElement("Search", "Button", (80, 680, 120, 36), goto="start_menu"),
            ],
        ),
        "start_menu": MockScreen(
            "Search",
            "SearchHost.exe",
            200,
            [
                MockElement("Search box", "Edit", (300, 500, 500, 40), editable=True, key="search"),
                MockElement(
                    "Notepad App", "ListItem", (300, 400, 500, 50), goto="notepad", visible=results_visible
                ),
            ],
            on_enter=lambda d: "notepad" if results_visible(d) else None,
        ),
        "notepad": MockScreen(
            "Untitled - Notepad",
            "notepad.exe",
            300,
            [
                MockElement("File", "MenuItem", (10, 40, 50, 28)),
                MockElement("Text editor", "Document", (0, 80, 1280, 600), editable=True, key="editor"),
            ],
            color=(250, 250, 250),
        ),
    }
    return MockDesktop(screens, "desktop")


def consequential_scenario() -> MockDesktop:
    """A mail compose window with a 'Send' button (used to test approval before sending)."""
    sent = {"count": 0}

    def send(d: MockDesktop) -> None:
        sent["count"] += 1
        d.log.append("SENT")

    screens = {
        "compose": MockScreen(
            "New message - Mail",
            "olk.exe",
            400,
            [
                MockElement("To", "Edit", (100, 100, 600, 32), editable=True, key="to"),
                MockElement("Message body", "Edit", (100, 150, 800, 300), editable=True, key="body"),
                MockElement("Send", "Button", (100, 480, 100, 36), on_click=send, goto="sent"),
            ],
        ),
        "sent": MockScreen(
            "Inbox - Mail",
            "olk.exe",
            401,
            [MockElement("New mail", "Button", (10, 40, 100, 30), goto="compose")],
        ),
    }
    return MockDesktop(screens, "compose")
