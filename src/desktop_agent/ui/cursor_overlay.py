"""Transparent, click-through, always-on-top overlay windows.

Coordinates: the agent works in physical screen pixels; Qt works in logical pixels. All painting
converts through :func:`desktop_agent.perception.coordinates.physical_to_logical` using the
screen's devicePixelRatio, so overlays line up at any Windows scaling (100%-300%).
"""

from __future__ import annotations

import ctypes
import sys
import time

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..perception.coordinates import physical_to_logical

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x20
WS_EX_LAYERED = 0x80000
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x80
WDA_EXCLUDEFROMCAPTURE = 0x11


def make_click_through(widget: QWidget) -> None:
    """Add WS_EX_TRANSPARENT|NOACTIVATE so the window never takes mouse input or focus."""
    if sys.platform != "win32":
        return
    hwnd = int(widget.winId())
    user32 = ctypes.windll.user32
    style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongPtrW(
        hwnd, GWL_EXSTYLE, style | WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
    )


def exclude_from_capture(widget: QWidget) -> bool:
    """Ask Windows to omit this window from screen captures (Windows 10 2004+)."""
    if sys.platform != "win32":
        return False
    try:
        return bool(
            ctypes.windll.user32.SetWindowDisplayAffinity(int(widget.winId()), WDA_EXCLUDEFROMCAPTURE)
        )
    except (AttributeError, OSError):
        return False


class OverlayWindow(QWidget):
    """Full-screen transparent window covering the primary screen."""

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        screen = QGuiApplication.primaryScreen()
        self.setGeometry(screen.geometry())
        self._screen = screen

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        make_click_through(self)

    @property
    def dpr(self) -> float:
        return float(self._screen.devicePixelRatio())

    def to_logical(self, x: float, y: float) -> QPointF:
        geo = self._screen.geometry()
        lx, ly = physical_to_logical(x, y, self.dpr, (0, 0), (geo.left(), geo.top()))
        return QPointF(lx - self.x(), ly - self.y())


class CursorHaloOverlay(OverlayWindow):
    """Translucent halo that follows the real cursor, plus click ripples."""

    HALO_RADIUS = 26

    def __init__(self) -> None:
        super().__init__()
        self._ripples: list[tuple[QPointF, float]] = []  # (logical position, start time)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self.update)

    def start(self) -> None:
        self.show()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()
        self._ripples.clear()

    def pulse(self, x: int, y: int) -> None:
        self._ripples.append((self.to_logical(x, y), time.monotonic()))

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        cursor = self.mapFromGlobal(QCursor.pos())
        pos = QPointF(cursor)
        painter.setPen(QPen(QColor(79, 140, 255, 230), 2))
        painter.setBrush(QColor(79, 140, 255, 55))
        painter.drawEllipse(pos, self.HALO_RADIUS, self.HALO_RADIUS)
        now = time.monotonic()
        alive = []
        for center, started in self._ripples:
            t = (now - started) / 0.6
            if t >= 1:
                continue
            alive.append((center, started))
            radius = 10 + 50 * t
            painter.setPen(QPen(QColor(255, 255, 255, int(220 * (1 - t))), 3))
            painter.setBrush(QColor(79, 140, 255, int(90 * (1 - t))))
            painter.drawEllipse(center, radius, radius)
        self._ripples = alive
