"""Native window enumeration and management (PyWin32 + ctypes)."""

from __future__ import annotations

import ctypes
import time
from typing import Protocol

from ..models import Rect, WindowInfo
from ..utils.logging import get_logger

log = get_logger("windows")

SW_MINIMIZE, SW_MAXIMIZE, SW_RESTORE = 6, 3, 9
WM_CLOSE = 0x0010


class WindowBackend(Protocol):
    def active_window(self) -> WindowInfo | None: ...
    def list_windows(self) -> list[WindowInfo]: ...
    def find_window(self, title_contains: str = "", process_name: str = "") -> WindowInfo | None: ...
    def focus(self, hwnd: int) -> bool: ...
    def maximize(self, hwnd: int) -> None: ...
    def minimize(self, hwnd: int) -> None: ...
    def restore(self, hwnd: int) -> None: ...
    def close(self, hwnd: int) -> None: ...


def _process_name(pid: int) -> str:
    """Executable file name for ``pid`` using the low-privilege query right."""
    if pid <= 0:
        return ""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_ulong(len(buf))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
        return ""
    finally:
        kernel32.CloseHandle(handle)


class Win32WindowManager:
    def __init__(self) -> None:
        import win32gui
        import win32process

        self._gui = win32gui
        self._proc = win32process

    def _info(self, hwnd: int, foreground_hwnd: int | None = None) -> WindowInfo | None:
        gui = self._gui
        try:
            if not gui.IsWindow(hwnd):
                return None
            left, top, right, bottom = gui.GetWindowRect(hwnd)
            _, pid = self._proc.GetWindowThreadProcessId(hwnd)
            return WindowInfo(
                hwnd=hwnd,
                title=gui.GetWindowText(hwnd),
                class_name=gui.GetClassName(hwnd),
                process_name=_process_name(pid),
                pid=pid,
                bounds=Rect(left=left, top=top, right=right, bottom=bottom),
                minimized=bool(gui.IsIconic(hwnd)),
                foreground=(hwnd == (foreground_hwnd or gui.GetForegroundWindow())),
            )
        except Exception:  # noqa: BLE001 - windows can vanish mid-query
            return None

    def active_window(self) -> WindowInfo | None:
        hwnd = self._gui.GetForegroundWindow()
        return self._info(hwnd, hwnd) if hwnd else None

    def list_windows(self) -> list[WindowInfo]:
        foreground = self._gui.GetForegroundWindow()
        found: list[WindowInfo] = []

        def visit(hwnd: int, _: object) -> bool:
            if self._gui.IsWindowVisible(hwnd) and self._gui.GetWindowText(hwnd).strip():
                info = self._info(hwnd, foreground)
                if info and info.bounds and (info.bounds.width > 0 or info.minimized):
                    found.append(info)
            return True

        self._gui.EnumWindows(visit, None)
        return found

    def find_window(self, title_contains: str = "", process_name: str = "") -> WindowInfo | None:
        needle, proc = title_contains.lower(), process_name.lower()
        for info in self.list_windows():
            if needle and needle not in info.title.lower():
                continue
            if proc and proc not in info.process_name.lower():
                continue
            return info
        return None

    def focus(self, hwnd: int) -> bool:
        gui = self._gui
        try:
            if gui.IsIconic(hwnd):
                gui.ShowWindow(hwnd, SW_RESTORE)
            # Windows blocks SetForegroundWindow from background processes unless ALT was pressed.
            ctypes.windll.user32.keybd_event(0x12, 0, 0, 0)
            ctypes.windll.user32.keybd_event(0x12, 0, 2, 0)
            gui.SetForegroundWindow(hwnd)
            time.sleep(0.15)
            return gui.GetForegroundWindow() == hwnd
        except Exception:  # noqa: BLE001
            log.warning("focus failed for hwnd %s", hwnd, exc_info=True)
            return False

    def maximize(self, hwnd: int) -> None:
        self._gui.ShowWindow(hwnd, SW_MAXIMIZE)

    def minimize(self, hwnd: int) -> None:
        self._gui.ShowWindow(hwnd, SW_MINIMIZE)

    def restore(self, hwnd: int) -> None:
        self._gui.ShowWindow(hwnd, SW_RESTORE)

    def close(self, hwnd: int) -> None:
        # WM_CLOSE is the polite request: apps with unsaved work show their own prompt.
        self._gui.PostMessage(hwnd, WM_CLOSE, 0, 0)

    def primary_screen_rect(self) -> Rect:
        user32 = ctypes.windll.user32
        return Rect(left=0, top=0, right=user32.GetSystemMetrics(0), bottom=user32.GetSystemMetrics(1))
