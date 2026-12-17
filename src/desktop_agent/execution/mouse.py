"""Smooth, interruptible movement of the *real* mouse cursor."""

from __future__ import annotations

import math
import time

from ..utils.logging import get_logger
from .cancellation import CancellationToken, UserIntervention
from .input_backend import InputBackend

log = get_logger("mouse")

_FRAME_SECONDS = 1 / 60
_BUTTONS = {"left", "right", "middle"}


def ease_in_out_quad(t: float) -> float:
    return 2 * t * t if t < 0.5 else -1 + (4 - 2 * t) * t


class MouseController:
    """All mouse activity goes through here.

    * movement is split into ~60 Hz segments so a stop request interrupts it within a frame
    * if the cursor is displaced from where we last put it, the *user* is moving the mouse and
      we raise :class:`UserIntervention` instead of fighting for control
    """

    def __init__(
        self,
        backend: InputBackend,
        token: CancellationToken,
        movement_duration: float = 0.8,
        intervention_threshold: int = 40,
    ) -> None:
        self.backend = backend
        self.token = token
        self.movement_duration = movement_duration
        self.intervention_threshold = intervention_threshold
        self._expected: tuple[int, int] | None = None
        self._held: set[str] = set()
        token.add_release_callback(self.release_all)

    # --- movement ----------------------------------------------------------
    def _check_intervention(self) -> None:
        if self._expected is None:
            return
        x, y = self.backend.position()
        if math.dist((x, y), self._expected) > self.intervention_threshold:
            self._expected = None
            raise UserIntervention("The mouse was moved manually; pausing so you stay in control.")

    def move_to(self, x: int, y: int, duration: float | None = None, track_intervention: bool = True) -> None:
        duration = self.movement_duration if duration is None else duration
        start = self.backend.position()
        if track_intervention and self._expected is not None:
            self._check_intervention()
        distance = math.dist(start, (x, y))
        if distance < 3 or duration <= 0:
            self.token.checkpoint()
            self.backend.move_to(x, y)
            self._expected = (x, y)
            return
        steps = max(2, int(duration / _FRAME_SECONDS))
        for i in range(1, steps + 1):
            self.token.checkpoint()
            eased = ease_in_out_quad(i / steps)
            px = round(start[0] + (x - start[0]) * eased)
            py = round(start[1] + (y - start[1]) * eased)
            self.backend.move_to(px, py)
            self._expected = (px, py)
            time.sleep(duration / steps)
            if track_intervention and i < steps:
                self._check_intervention()
        self.backend.move_to(x, y)
        self._expected = (x, y)

    def is_at(self, x: int, y: int, tolerance: int = 6) -> bool:
        return math.dist(self.backend.position(), (x, y)) <= tolerance

    # --- clicks ------------------------------------------------------------
    def click(self, button: str = "left", clicks: int = 1) -> None:
        if button not in _BUTTONS:
            raise ValueError(f"unsupported mouse button {button!r}")
        self.token.checkpoint()
        self._check_intervention()
        self.backend.click(button=button, clicks=clicks)

    def mouse_down(self, button: str = "left") -> None:
        self.token.checkpoint()
        self.backend.mouse_down(button)
        self._held.add(button)

    def mouse_up(self, button: str = "left") -> None:
        self.backend.mouse_up(button)
        self._held.discard(button)

    def drag(self, start: tuple[int, int], end: tuple[int, int], button: str = "left") -> None:
        """Press at ``start``, glide to ``end`` and release. Always releases the button."""
        self.move_to(*start)
        try:
            self.mouse_down(button)
            self.token.sleep(0.15)
            self.move_to(*end, duration=max(0.4, self.movement_duration))
            self.token.sleep(0.1)
        finally:
            self.mouse_up(button)

    def scroll(self, amount: int, horizontal: bool = False) -> None:
        """Positive scrolls up/right, negative down/left (PyAutoGUI convention)."""
        remaining = amount
        step = 1 if amount > 0 else -1
        while remaining != 0:
            self.token.checkpoint()
            self._check_intervention()
            chunk = step * min(abs(remaining), 3)
            (self.backend.hscroll if horizontal else self.backend.scroll)(chunk * 120)
            remaining -= chunk
            time.sleep(0.05)

    def release_all(self) -> None:
        for button in list(self._held):
            try:
                self.backend.mouse_up(button)
            except Exception:  # noqa: BLE001
                log.exception("failed to release %s button", button)
        self._held.clear()
