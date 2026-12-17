"""Loop detection and recovery strategy selection."""

from __future__ import annotations

from dataclasses import dataclass

from .state import ActionRecord, ErrorInfo

SIDE_EFFECT_ACTIONS = {"press_key", "keyboard_shortcut", "type_text", "drag_and_drop", "close_window"}


def action_signature(action_name: str, target: str, text: str = "") -> str:
    return f"{action_name}|{target}|{text[:40]}"


class RepeatDetector:
    """Detects the same action on the same target with no change in screen state."""

    def __init__(self, limit: int = 3) -> None:
        self.limit = limit
        self._last_signature = ""
        self._last_state = -1
        self._count = 0

    def reset(self) -> None:
        self._last_signature, self._last_state, self._count = "", -1, 0

    def record(self, record: ActionRecord) -> bool:
        """Return True when the action has repeated ``limit`` times without progress."""
        same_action = record.signature == self._last_signature
        same_state = record.state_hash == self._last_state
        if same_action and same_state:
            self._count += 1
        else:
            self._count = 1
        self._last_signature, self._last_state = record.signature, record.state_hash
        return self._count >= self.limit


@dataclass
class RecoveryDecision:
    kind: str  # retry | ask_user | fail | pause
    feedback: str = ""
    wait_seconds: float = 0.0
    message: str = ""


def decide_recovery(
    error: ErrorInfo, retry_count: int, max_retries: int, can_ask_user: bool = True
) -> RecoveryDecision:
    """Choose what to do about ``error``. ``retry_count`` is the number of consecutive failures so far."""
    kind = error.kind
    if not error.retryable:
        return RecoveryDecision("fail", message=error.message)
    if kind == "intervention":
        return RecoveryDecision(
            "pause",
            feedback="The user touched the mouse/keyboard; the previous action was abandoned. Re-check the screen.",
        )
    if kind == "manual_entry":
        return RecoveryDecision(
            "ask_user",
            feedback=f"{error.message} Ask the user to enter it themselves using request_user_input with sensitive=true.",
            message=error.message,
        )
    if kind == "blocked":
        if retry_count >= 1:
            return RecoveryDecision("fail", message=f"Stopped: {error.message}")
        return RecoveryDecision(
            "retry",
            feedback=f"That action is not permitted: {error.message}. Choose a different, permitted approach or call fail.",
        )
    if kind == "denied":
        if retry_count >= 1:
            return RecoveryDecision("fail", message="The user declined the consequential action.")
        return RecoveryDecision(
            "retry",
            feedback="The user DENIED that action. Do not retry it. Pick another approach or ask the user what they want.",
        )
    if kind == "stale":
        # Re-observing fixes this and is cheap, so it is tolerated more than other failures.
        if retry_count >= max_retries + 2:
            return RecoveryDecision("fail", message=f"The screen kept changing: {error.message}")
        return RecoveryDecision("retry", wait_seconds=0.5)
    if retry_count >= max_retries:
        if can_ask_user and kind in {"grounding", "verification", "repeated", "execution"}:
            return RecoveryDecision(
                "ask_user", message=f"I am stuck ({error.message}). How should I proceed?"
            )
        return RecoveryDecision("fail", message=f"Giving up after {retry_count} attempts: {error.message}")
    if kind == "grounding":
        return RecoveryDecision(
            "retry",
            wait_seconds=0.3,
            feedback=f"Could not locate the target: {error.message}. Use an element_id from the list, `zoom` into the area, or scroll/wait if it is not visible.",
        )
    if kind == "validation":
        return RecoveryDecision(
            "retry", feedback=f"The action was rejected: {error.message}. Fix the arguments."
        )
    if kind == "execution":
        return RecoveryDecision(
            "retry",
            wait_seconds=1.0,
            feedback=f"The action failed to execute: {error.message}. Try another method.",
        )
    if kind == "verification":
        return RecoveryDecision(
            "retry",
            wait_seconds=1.0,
            feedback=f"The last action did not have the expected effect: {error.message}. The app may still be loading; re-check, then try a different approach.",
        )
    if kind == "repeated":
        return RecoveryDecision(
            "retry",
            feedback=f"You repeated the same action with no progress: {error.message}. You MUST try something different now.",
        )
    if kind == "llm":
        return RecoveryDecision(
            "retry",
            wait_seconds=1.0,
            feedback="Your last reply was not usable. Reply with exactly one valid JSON action.",
        )
    return RecoveryDecision("retry", wait_seconds=0.5, feedback=error.message)
