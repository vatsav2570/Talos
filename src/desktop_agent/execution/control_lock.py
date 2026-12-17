"""Machine-wide lock: only one process may drive the physical mouse/keyboard at a time.

The GUI application holds it for the duration of a task; the optional standalone MCP server takes it
per tool call. Whoever does not get it reports "desktop busy" instead of competing for the cursor.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager

MUTEX_NAME = "Local\\DesktopAIAgentControl"
_WAIT_OBJECT_0, _WAIT_ABANDONED = 0, 0x80


class DesktopBusy(RuntimeError):
    pass


class ControlLock:
    """Named Windows mutex (thread-affine: release from the thread that acquired it)."""

    def __init__(self, name: str = MUTEX_NAME) -> None:
        self.name = name
        self._handle = None
        self._held = False
        self._fallback = threading.Lock()
        try:
            import win32event

            self._we = win32event
            self._handle = win32event.CreateMutex(None, False, name)
        except ImportError:  # non-Windows environments (tests)
            self._we = None

    def acquire(self, timeout: float = 0.0) -> bool:
        if self._we is None:
            return (
                self._fallback.acquire(timeout=timeout) if timeout else self._fallback.acquire(blocking=False)
            )
        result = self._we.WaitForSingleObject(self._handle, int(timeout * 1000))
        self._held = result in (_WAIT_OBJECT_0, _WAIT_ABANDONED)
        return self._held

    def release(self) -> None:
        if self._we is None:
            if self._fallback.locked():
                self._fallback.release()
            return
        if self._held:
            self._we.ReleaseMutex(self._handle)
            self._held = False

    @contextmanager
    def hold(self, timeout: float = 0.0):
        if not self.acquire(timeout):
            raise DesktopBusy(
                "Another Desktop AI Agent instance is currently controlling the mouse and keyboard."
            )
        try:
            yield
        finally:
            self.release()


def wait_until_free(lock: ControlLock, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if lock.acquire(0):
            lock.release()
            return True
        time.sleep(0.1)
    return False
