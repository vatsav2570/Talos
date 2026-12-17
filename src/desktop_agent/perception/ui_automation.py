"""Windows UI Automation inspection through Pywinauto's UIA backend.

COM note: Qt owns the main thread (a single-threaded apartment). All UIA work therefore happens on
the agent's worker thread. Pywinauto/comtypes is imported lazily on that thread, so COM is initialised
there (STA, pywinauto's own choice) and never conflicts with Qt's apartment on the GUI thread.
"""

from __future__ import annotations

import ctypes
import threading
import time
from collections import deque

from ..models import Rect, UIElement
from ..utils.logging import get_logger

log = get_logger("uia")

_com_state = threading.local()

# Controls worth showing to the model. Text is kept because results (e.g. a calculator display)
# are usually exposed as named Text elements.
INTERACTIVE_TYPES = {
    "Button",
    "SplitButton",
    "CheckBox",
    "RadioButton",
    "ComboBox",
    "Edit",
    "Hyperlink",
    "ListItem",
    "MenuItem",
    "TabItem",
    "TreeItem",
    "Slider",
    "Spinner",
    "DataItem",
    "Document",
    "Text",
    "Image",
    "Menu",
    "MenuBar",
    "List",
    "Tab",
    "ToolBar",
    "Pane",
    "Group",
    "Window",
    "TitleBar",
    "Custom",
}
VALUE_TYPES = {"Edit", "Document", "ComboBox"}
PATTERNS_BY_TYPE = {  # inferred from the control type, not queried per element (too slow)
    "Button": ["Invoke"],
    "SplitButton": ["Invoke", "ExpandCollapse"],
    "CheckBox": ["Toggle"],
    "RadioButton": ["SelectionItem"],
    "ComboBox": ["ExpandCollapse", "Value"],
    "Edit": ["Value", "Text"],
    "Hyperlink": ["Invoke"],
    "ListItem": ["SelectionItem"],
    "MenuItem": ["Invoke", "ExpandCollapse"],
    "TabItem": ["SelectionItem"],
    "TreeItem": ["ExpandCollapse", "SelectionItem"],
    "Slider": ["RangeValue"],
    "Document": ["Text"],
}
# Types that carry meaning only if they have a name
NAMED_ONLY = {
    "Text",
    "Image",
    "Pane",
    "Group",
    "Custom",
    "Window",
    "List",
    "Menu",
    "MenuBar",
    "Tab",
    "ToolBar",
    "TitleBar",
}
PRIORITY = {
    "Button": 0,
    "Edit": 0,
    "MenuItem": 1,
    "TabItem": 1,
    "ListItem": 1,
    "CheckBox": 1,
    "RadioButton": 1,
    "ComboBox": 1,
    "Hyperlink": 1,
    "SplitButton": 1,
    "Document": 1,
    "TreeItem": 2,
    "Text": 3,
}


def ensure_com_initialised() -> None:
    """Join the multithreaded COM apartment for the *current* thread (idempotent)."""
    if getattr(_com_state, "done", False):
        return
    try:
        hr = ctypes.windll.ole32.CoInitializeEx(
            None, 0x2
        )  # COINIT_APARTMENTTHREADED (what pywinauto/comtypes use)
        # S_OK=0, S_FALSE=1 (already initialised), RPC_E_CHANGED_MODE: thread already STA - fine
        if hr not in (0, 1, -2147417850):
            log.warning("CoInitializeEx returned 0x%08X", hr & 0xFFFFFFFF)
    except OSError:
        log.exception("CoInitializeEx failed")
    _com_state.done = True


class PywinautoUIA:
    def __init__(self, window_manager) -> None:
        self._windows = window_manager
        self._lib = None

    def _ensure(self):
        if self._lib is None:
            # Importing pywinauto initialises COM (STA) on *this* worker thread, never on the Qt thread.
            from pywinauto.uia_element_info import UIAElementInfo

            self._lib = UIAElementInfo
        ensure_com_initialised()  # other worker threads join an STA as well
        return self._lib

    # --- public API --------------------------------------------------------
    def get_elements(
        self, hwnd: int | None, include_taskbar: bool = True, max_elements: int = 220
    ) -> list[UIElement]:
        started = time.perf_counter()
        info_cls = self._ensure()
        results: list[UIElement] = []
        roots: list[tuple[int, int]] = []  # (hwnd, budget)
        if hwnd:
            roots.append((hwnd, max_elements))
        if include_taskbar:
            taskbar = self._find_taskbar()
            if taskbar and taskbar != hwnd:
                roots.append((taskbar, 40))
        for root_hwnd, budget in roots:
            try:
                root = info_cls(handle_or_elem=root_hwnd)
                results.extend(self._walk(root, root_hwnd, budget, start_id=len(results) + 1))
            except Exception:  # noqa: BLE001 - windows disappear or deny access
                log.warning("UIA walk failed for hwnd %s", root_hwnd, exc_info=True)
        log.debug("UIA found %d elements in %.0f ms", len(results), (time.perf_counter() - started) * 1000)
        return results

    # --- internals ---------------------------------------------------------
    @staticmethod
    def _find_taskbar() -> int | None:
        hwnd = ctypes.windll.user32.FindWindowW("Shell_TrayWnd", None)
        return int(hwnd) or None

    def _walk(self, root, root_hwnd: int, budget: int, start_id: int, max_depth: int = 14) -> list[UIElement]:
        """Breadth-first walk with a time and size budget (Chrome/Office trees are enormous)."""
        deadline = time.monotonic() + 2.5
        screen_w = ctypes.windll.user32.GetSystemMetrics(0)
        screen_h = ctypes.windll.user32.GetSystemMetrics(1)
        queue: deque = deque([(root, 0, "")])
        collected: list[tuple[int, UIElement]] = []
        next_id = start_id
        while queue and time.monotonic() < deadline and len(collected) < budget * 2:
            node, depth, parent_label = queue.popleft()
            try:
                children = node.children()
            except Exception:  # noqa: BLE001
                continue
            for child in children:
                try:
                    element = self._to_element(child, next_id, root_hwnd, parent_label, screen_w, screen_h)
                    if element is not None:
                        collected.append((PRIORITY.get(element.control_type, 4), element))
                        next_id += 1
                    if depth + 1 < max_depth:
                        label = f"{child.control_type}:{(child.name or '')[:30]}"
                        queue.append((child, depth + 1, label))
                except Exception:  # noqa: BLE001
                    continue
        # keep the most useful controls, but present them in discovery (reading) order
        keep = {id(e) for _, e in sorted(collected, key=lambda t: t[0])[:budget]}
        return [e for _, e in collected if id(e) in keep]

    def _to_element(self, node, element_id: int, root_hwnd: int, parent: str, screen_w: int, screen_h: int):
        control_type = node.control_type or "Unknown"
        if control_type not in INTERACTIVE_TYPES:
            return None
        if not node.visible:
            return None
        name = " ".join((node.name or "").split())
        automation_id = (node.automation_id or "").strip()
        if control_type in NAMED_ONLY and not name:
            return None
        rect = node.rectangle
        bounds = Rect(left=rect.left, top=rect.top, right=rect.right, bottom=rect.bottom)
        if bounds.width <= 1 or bounds.height <= 1:
            return None
        if bounds.right <= 0 or bounds.bottom <= 0 or bounds.left >= screen_w or bounds.top >= screen_h:
            return None  # off-screen
        enabled = bool(node.enabled)
        value = None
        is_password = False
        if control_type in VALUE_TYPES:
            value, is_password = self._read_value(node)
        return UIElement(
            element_id=element_id,
            name=name[:200],
            control_type=control_type,
            automation_id=automation_id[:80],
            bounds=bounds,
            enabled=enabled,
            visible=True,
            patterns=PATTERNS_BY_TYPE.get(control_type, []),
            window_handle=root_hwnd,
            parent=parent or None,
            value=value,
            is_password=is_password,
        )

    @staticmethod
    def _read_value(node) -> tuple[str | None, bool]:
        """Best-effort text/value of an edit control; passwords are never read."""
        try:
            elem = node.element
            if bool(elem.CurrentIsPassword):
                return None, True
        except Exception:  # noqa: BLE001
            pass
        try:
            text = node.rich_text if hasattr(node, "rich_text") else ""
            text = (text or "").strip()
            return (text[:300] or None), False
        except Exception:  # noqa: BLE001
            return None, False
