"""Global emergency-stop and pause hotkeys (pynput), independent of the agent loop."""

from __future__ import annotations

from collections.abc import Callable

from ..execution.cancellation import CancellationToken
from ..utils.logging import get_logger

log = get_logger("hotkeys")

_SPECIAL = {
    "ctrl",
    "alt",
    "shift",
    "esc",
    "enter",
    "tab",
    "space",
    "backspace",
    "delete",
    "home",
    "end",
    "pause",
    "insert",
    "up",
    "down",
    "left",
    "right",
    "cmd",
}


def to_pynput_hotkey(spec: str) -> str:
    """``"Ctrl+Alt+Esc"`` -> ``"<ctrl>+<alt>+<esc>"`` (pynput GlobalHotKeys syntax)."""
    parts = [p.strip().lower() for p in spec.replace(" ", "").split("+") if p.strip()]
    if len(parts) < 2:
        raise ValueError(f"hotkey '{spec}' needs a modifier plus a key (e.g. ctrl+alt+esc)")
    aliases = {
        "control": "ctrl",
        "escape": "esc",
        "windows": "cmd",
        "win": "cmd",
        "return": "enter",
        "pgup": "page_up",
        "pgdn": "page_down",
    }
    out = []
    for part in parts:
        part = aliases.get(part, part)
        if (
            part in _SPECIAL
            or (part.startswith("f") and part[1:].isdigit())
            or part in {"page_up", "page_down"}
        ):
            out.append(f"<{part}>")
        elif len(part) == 1:
            out.append(part)
        else:
            raise ValueError(f"unsupported key '{part}' in hotkey '{spec}'")
    return "+".join(out)


class EmergencyStop:
    """Listens for the global stop/pause hotkeys on its own thread."""

    def __init__(
        self,
        token: CancellationToken,
        stop_hotkey: str = "ctrl+alt+esc",
        pause_hotkey: str = "ctrl+alt+p",
        on_stop: Callable[[], None] | None = None,
        on_pause_toggle: Callable[[bool], None] | None = None,
    ) -> None:
        self.token = token
        self.stop_hotkey = stop_hotkey
        self.pause_hotkey = pause_hotkey
        self.on_stop = on_stop
        self.on_pause_toggle = on_pause_toggle
        self._listener = None

    def trigger_stop(self) -> None:
        self.token.emergency_stop("Emergency stop hotkey pressed")
        if self.on_stop:
            self.on_stop()

    def toggle_pause(self) -> None:
        if self.token.is_cancelled:
            return
        if self.token.is_paused:
            self.token.resume()
            paused = False
        else:
            self.token.pause("hotkey")
            paused = True
        if self.on_pause_toggle:
            self.on_pause_toggle(paused)

    def start(self) -> None:
        from pynput import keyboard

        self.stop()
        mapping = {
            to_pynput_hotkey(self.stop_hotkey): self.trigger_stop,
            to_pynput_hotkey(self.pause_hotkey): self.toggle_pause,
        }
        self._listener = keyboard.GlobalHotKeys(mapping)
        self._listener.daemon = True
        self._listener.start()
        log.info("hotkeys active: stop=%s pause=%s", self.stop_hotkey, self.pause_hotkey)

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
