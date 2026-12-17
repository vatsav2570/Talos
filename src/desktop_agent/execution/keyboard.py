"""Keyboard control: interruptible typing, clipboard paste for Unicode, shortcuts."""

from __future__ import annotations

import time

from ..utils.logging import get_logger
from .cancellation import CancellationToken
from .clipboard import ClipboardBackend, preserved_clipboard
from .input_backend import InputBackend

log = get_logger("keyboard")

_CHUNK = 6  # characters typed between cancellation checks


def needs_clipboard(text: str) -> bool:
    """PyAutoGUI.write cannot reliably type non-ASCII, tabs, or multi-line text."""
    return (not text.isascii()) or ("\n" in text) or ("\r" in text) or ("\t" in text) or len(text) > 400


class KeyboardController:
    def __init__(
        self,
        backend: InputBackend,
        clipboard: ClipboardBackend,
        token: CancellationToken,
        typing_interval: float = 0.02,
    ) -> None:
        self.backend = backend
        self.clipboard = clipboard
        self.token = token
        self.typing_interval = typing_interval
        self._held: set[str] = set()
        token.add_release_callback(self.release_all)

    def type_text(self, text: str) -> str:
        """Type ``text`` and return the method used (``"keys"`` or ``"clipboard"``)."""
        self.token.checkpoint()
        if needs_clipboard(text):
            self._paste(text)
            return "clipboard"
        for i in range(0, len(text), _CHUNK):
            self.token.checkpoint()
            self.backend.write(text[i : i + _CHUNK], interval=self.typing_interval)
        return "keys"

    def _paste(self, text: str) -> None:
        with preserved_clipboard(self.clipboard):
            self.clipboard.set_text(text)
            self.token.checkpoint()
            time.sleep(0.05)
            self.backend.hotkey("ctrl", "v")
            # give the target application time to read the clipboard before we restore it
            self.token.sleep(0.25)

    def press_key(self, key: str, repeat: int = 1) -> None:
        for _ in range(repeat):
            self.token.checkpoint()
            self.backend.press(key)
            time.sleep(0.04)

    def hotkey(self, keys: list[str]) -> None:
        self.token.checkpoint()
        for key in keys:
            self._held.add(key)
        try:
            self.backend.hotkey(*keys)
        finally:
            self._held.clear()

    def release_all(self) -> None:
        for key in list(self._held):
            try:
                self.backend.key_up(key)
            except Exception:  # noqa: BLE001
                log.exception("failed to release key %s", key)
        self._held.clear()
        # Modifiers are the keys that hurt most when left stuck down.
        for key in ("ctrl", "shift", "alt", "win"):
            try:
                self.backend.key_up(key)
            except Exception:  # noqa: BLE001
                pass
