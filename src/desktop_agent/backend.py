"""Bundle of the OS-facing services so the whole stack can run against real or mock desktops."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .execution.clipboard import ClipboardBackend
from .execution.input_backend import InputBackend
from .execution.windows import WindowBackend
from .models import UIElement
from .perception.screenshot import ScreenCapturer


class UIAProvider(Protocol):
    def get_elements(
        self, hwnd: int | None, include_taskbar: bool = True, max_elements: int = 220
    ) -> list[UIElement]: ...


@dataclass
class DesktopBackend:
    capturer: ScreenCapturer
    input: InputBackend
    windows: WindowBackend
    uia: UIAProvider
    clipboard: ClipboardBackend
    cursor_provider: object  # Callable[[], tuple[int, int]]
    simulated: bool = False


def create_real_backend() -> DesktopBackend:
    """Backend that drives the actual Windows desktop (Windows only)."""
    from .execution.clipboard import Win32Clipboard
    from .execution.input_backend import PyAutoGUIBackend
    from .execution.windows import Win32WindowManager
    from .perception.screenshot import MSSCapturer, cursor_position
    from .perception.ui_automation import PywinautoUIA

    windows = Win32WindowManager()
    return DesktopBackend(
        capturer=MSSCapturer(),
        input=PyAutoGUIBackend(),
        windows=windows,
        uia=PywinautoUIA(windows),
        clipboard=Win32Clipboard(),
        cursor_provider=cursor_position,
        simulated=False,
    )
