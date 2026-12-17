"""Thread-safe bridge between the agent thread and the Qt overlay widgets.

The agent runs on a worker thread, but widgets may only be touched on the Qt main thread. Every
public method here just emits a signal; the slots run on the main thread.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtWidgets import QApplication

from ..models import Rect
from .cursor_overlay import CursorHaloOverlay
from .floating_panel import FloatingPanel
from .target_overlay import TargetBoxOverlay


class OverlayController(QObject):
    """Implements the executor's ``OverlayPort``."""

    _target = Signal(object, str)
    _clear = Signal()
    _pulse = Signal(int, int)
    _operation = Signal(str)
    _hidden = Signal(bool, object)
    _activate = Signal(bool)
    target_changed = Signal(object)  # Rect | None, for the live preview in the main window

    def __init__(self, halo: CursorHaloOverlay, box: TargetBoxOverlay, panel: FloatingPanel) -> None:
        super().__init__()
        self.halo, self.box, self.panel = halo, box, panel
        self._active = False
        self._target.connect(self._on_target, Qt.ConnectionType.QueuedConnection)
        self._clear.connect(self._on_clear, Qt.ConnectionType.QueuedConnection)
        self._pulse.connect(self.halo.pulse, Qt.ConnectionType.QueuedConnection)
        self._operation.connect(self.panel.set_operation, Qt.ConnectionType.QueuedConnection)
        self._hidden.connect(self._on_hidden, Qt.ConnectionType.QueuedConnection)
        self._activate.connect(self._on_activate, Qt.ConnectionType.QueuedConnection)

    # --- OverlayPort (called from the worker thread) ---------------------------------------
    def show_target(self, rect: Rect | None, label: str) -> None:
        self._target.emit(rect, label)

    def clear_target(self) -> None:
        self._clear.emit()

    def pulse(self, x: int, y: int) -> None:
        self._pulse.emit(x, y)

    def set_operation(self, text: str) -> None:
        self._operation.emit(text)

    def set_active(self, active: bool) -> None:
        self._active = active
        self._activate.emit(active)

    @contextmanager
    def capture_guard(self):
        """Hide halo/target (and the panel if it cannot be excluded from capture) during a screenshot."""
        if not self._active:
            yield
            return
        ack = threading.Event()
        self._hidden.emit(True, ack)
        ack.wait(1.5)
        time.sleep(0.06)  # let the compositor present a frame without the overlays
        try:
            yield
        finally:
            self._hidden.emit(False, None)

    # --- slots (main thread) ------------------------------------------------------------------
    @Slot(object, str)
    def _on_target(self, rect, label: str) -> None:
        self.box.show_target(rect, label)
        self.target_changed.emit(rect)

    @Slot()
    def _on_clear(self) -> None:
        self.box.clear()
        self.target_changed.emit(None)

    @Slot(bool, object)
    def _on_hidden(self, hidden: bool, ack) -> None:
        if hidden:
            self.halo.hide()
            self.box.hide()
            if not self.panel.captured_excluded:
                self.panel.hide()
            QApplication.processEvents()
            if ack is not None:
                ack.set()
        else:
            if self._active:
                self.halo.show()
                self.box.show()
                if not self.panel.captured_excluded:
                    self.panel.show()

    @Slot(bool)
    def _on_activate(self, active: bool) -> None:
        if active:
            self.halo.start()
            self.box.show()
            self.panel.show()
        else:
            self.halo.stop()
            self.box.clear()
            self.box.hide()
