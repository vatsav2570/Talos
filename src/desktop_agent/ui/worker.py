"""Background execution of agent tasks plus the thread-safe bridges to dialogs."""

from __future__ import annotations

import concurrent.futures
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Signal, Slot

from ..agent.graph import DesktopAgent
from ..execution.cancellation import CancellationToken
from ..execution.control_lock import ControlLock
from ..safety.approvals import ApprovalDecision, ApprovalRequest
from ..utils.logging import get_logger, redact

log = get_logger("worker")


class UiBridge(QObject):
    """Lets the agent thread ask the main thread for approvals / input and wait for the answer."""

    approval_requested = Signal(object, object)  # ApprovalRequest, Future
    input_requested = Signal(str, bool, object)  # question, sensitive, Future

    def __init__(self, token: CancellationToken) -> None:
        super().__init__()
        self.token = token

    def _wait(self, future: concurrent.futures.Future) -> Any:
        """Block the worker while the dialog is open, but stay responsive to a stop request."""
        while True:
            try:
                return future.result(timeout=0.1)
            except concurrent.futures.TimeoutError:
                if self.token.is_cancelled:
                    future.cancel()
                    return None

    def approval_handler(self, request: ApprovalRequest) -> ApprovalDecision:
        future: concurrent.futures.Future = concurrent.futures.Future()
        self.approval_requested.emit(request, future)
        granted = self._wait(future)
        return ApprovalDecision(bool(granted), request.binding, "" if granted else "denied or cancelled")

    def user_input_handler(self, question: str, sensitive: bool) -> str | None:
        future: concurrent.futures.Future = concurrent.futures.Future()
        self.input_requested.emit(question, sensitive, future)
        return self._wait(future)


class AgentWorker(QObject):
    """Runs one task at a time on its own QThread."""

    event = Signal(object)
    finished = Signal(object)

    def __init__(
        self,
        agent_factory: Callable[[Callable[[dict], None]], DesktopAgent],
        lock: ControlLock,
        token: CancellationToken,
    ) -> None:
        super().__init__()
        self._factory = agent_factory
        self._lock = lock
        self._token = token

    @Slot(str)
    def run_task(self, instruction: str) -> None:
        result: dict[str, Any]
        if not self._lock.acquire(0):
            result = {
                "status": "failed",
                "final_result": "Another Desktop AI Agent instance is controlling the mouse and keyboard.",
                "step": 0,
            }
            self.event.emit(
                {
                    "type": "finished",
                    "status": "failed",
                    "summary": result["final_result"],
                    "steps": 0,
                    "metrics": {},
                    "time": time.time(),
                }
            )
            self.finished.emit(result)
            return
        try:
            agent = self._factory(self.event.emit)
            result = agent.run(instruction)
        except Exception as exc:  # noqa: BLE001 - never let the thread die silently
            log.exception("task crashed")
            message = f"Internal error: {type(exc).__name__}: {redact(exc)}"[:300]
            result = {"status": "failed", "final_result": message, "step": 0}
            self.event.emit(
                {
                    "type": "finished",
                    "status": "failed",
                    "summary": message,
                    "steps": 0,
                    "metrics": {},
                    "time": time.time(),
                }
            )
        finally:
            self._lock.release()
        self.finished.emit(result)
