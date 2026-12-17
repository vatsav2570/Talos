"""Thread-safe cancellation / pause primitives shared by every desktop operation.

The emergency stop talks to this token directly; it does *not* go through the LangGraph loop,
so a stop works even while the graph is blocked waiting for the LLM.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from ..utils.logging import get_logger

log = get_logger("cancellation")


class TaskCancelled(Exception):
    """Raised inside any cancellable operation after a stop was requested."""


class UserIntervention(Exception):
    """The user moved the mouse / touched the keyboard while the agent was driving."""


class CancellationToken:
    def __init__(self) -> None:
        self._cancelled = threading.Event()
        self._running = threading.Event()  # set => not paused
        self._running.set()
        self._emergency = False
        self._reason = ""
        self._lock = threading.Lock()
        self._release_callbacks: list[Callable[[], None]] = []

    # --- state -------------------------------------------------------------
    @property
    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()

    @property
    def is_paused(self) -> bool:
        return not self._running.is_set()

    @property
    def emergency_stopped(self) -> bool:
        return self._emergency

    @property
    def reason(self) -> str:
        return self._reason

    # --- control -----------------------------------------------------------
    def cancel(self, reason: str = "Stopped by user") -> None:
        with self._lock:
            self._reason = self._reason or reason
            self._cancelled.set()
            self._running.set()  # wake any thread blocked in checkpoint()
        log.warning("Cancellation requested: %s", reason)
        self.release_all()

    def emergency_stop(self, reason: str = "Emergency stop") -> None:
        self._emergency = True
        self.cancel(reason)

    def pause(self, reason: str = "") -> None:
        if not self.is_cancelled:
            self._running.clear()
            log.info("Paused %s", reason)

    def resume(self) -> None:
        self._running.set()

    def reset(self) -> None:
        """Prepare for a *new* task. Only called by an explicit user action."""
        with self._lock:
            self._cancelled.clear()
            self._running.set()
            self._emergency = False
            self._reason = ""

    # --- cooperative checks ------------------------------------------------
    def checkpoint(self) -> None:
        """Raise if cancelled; block while paused."""
        if self._cancelled.is_set():
            raise TaskCancelled(self._reason or "cancelled")
        while not self._running.is_set():
            self._running.wait(0.05)
            if self._cancelled.is_set():
                raise TaskCancelled(self._reason or "cancelled")

    def sleep(self, seconds: float) -> None:
        """Interruptible sleep (wakes within ~20 ms of a stop)."""
        deadline = time.monotonic() + max(0.0, seconds)
        while True:
            self.checkpoint()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.02, remaining))

    # --- input release -----------------------------------------------------
    def add_release_callback(self, callback: Callable[[], None]) -> None:
        self._release_callbacks.append(callback)

    def release_all(self) -> None:
        """Release held mouse buttons / keys. Never raises."""
        for callback in list(self._release_callbacks):
            try:
                callback()
            except Exception:  # noqa: BLE001
                log.exception("release callback failed")
