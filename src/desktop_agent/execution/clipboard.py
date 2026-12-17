"""Clipboard access for Unicode text insertion, preserving the user's clipboard text."""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Protocol

from ..utils.logging import get_logger

log = get_logger("clipboard")


class ClipboardBackend(Protocol):
    def get_text(self) -> str | None: ...
    def set_text(self, text: str) -> None: ...
    def clear(self) -> None: ...


class Win32Clipboard:
    """Native Windows clipboard (retries because other apps may briefly lock it)."""

    def __init__(self, attempts: int = 10) -> None:
        import win32clipboard
        import win32con

        self._wc = win32clipboard
        self._con = win32con
        self._attempts = attempts

    def _open(self) -> None:
        for _ in range(self._attempts):
            try:
                self._wc.OpenClipboard()
                return
            except Exception:  # noqa: BLE001 - pywintypes.error when locked
                time.sleep(0.03)
        raise RuntimeError("clipboard is locked by another application")

    def get_text(self) -> str | None:
        self._open()
        try:
            if self._wc.IsClipboardFormatAvailable(self._con.CF_UNICODETEXT):
                return self._wc.GetClipboardData(self._con.CF_UNICODETEXT)
            return None
        finally:
            self._wc.CloseClipboard()

    def set_text(self, text: str) -> None:
        self._open()
        try:
            self._wc.EmptyClipboard()
            self._wc.SetClipboardData(self._con.CF_UNICODETEXT, text)
        finally:
            self._wc.CloseClipboard()

    def clear(self) -> None:
        self._open()
        try:
            self._wc.EmptyClipboard()
        finally:
            self._wc.CloseClipboard()


class MemoryClipboard:
    """In-memory clipboard for tests and simulation mode."""

    def __init__(self) -> None:
        self.text: str | None = None

    def get_text(self) -> str | None:
        return self.text

    def set_text(self, text: str) -> None:
        self.text = text

    def clear(self) -> None:
        self.text = None


@contextmanager
def preserved_clipboard(backend: ClipboardBackend):
    """Restore the previous *text* clipboard content on exit.

    Non-text clipboard formats (images, files) cannot be restored; in that case the clipboard is
    cleared afterwards rather than leaving typed text (which may be sensitive) behind.
    """
    previous = None
    try:
        previous = backend.get_text()
    except Exception:  # noqa: BLE001
        log.debug("could not read clipboard before paste", exc_info=True)
    try:
        yield
    finally:
        try:
            if previous is not None:
                backend.set_text(previous)
            else:
                backend.clear()
        except Exception:  # noqa: BLE001
            log.warning("could not restore clipboard", exc_info=True)
