"""Bounding box drawn around the element the agent is about to act on."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen

from ..models import Rect
from .cursor_overlay import OverlayWindow


class TargetBoxOverlay(OverlayWindow):
    def __init__(self) -> None:
        super().__init__()
        self._rect: QRectF | None = None
        self._label = ""

    def show_target(self, rect: Rect | None, label: str) -> None:
        if rect is None:
            self._rect = None
        else:
            top_left = self.to_logical(rect.left, rect.top)
            bottom_right = self.to_logical(rect.right, rect.bottom)
            self._rect = QRectF(top_left, bottom_right).normalized()
        self._label = label
        self.show()
        self.update()

    def clear(self) -> None:
        self._rect = None
        self._label = ""
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._rect is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(255, 196, 0, 255), 3))
        painter.setBrush(QColor(255, 196, 0, 40))
        painter.drawRoundedRect(self._rect.adjusted(-2, -2, 2, 2), 4, 4)
        if self._label:
            font = QFont("Segoe UI", 10)
            font.setBold(True)
            painter.setFont(font)
            metrics = painter.fontMetrics()
            text = self._label[:70]
            width = metrics.horizontalAdvance(text) + 16
            tag = QRectF(self._rect.left(), max(0.0, self._rect.top() - 26), width, 22)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 196, 0, 235))
            painter.drawRoundedRect(tag, 4, 4)
            painter.setPen(QColor(25, 20, 0))
            painter.drawText(tag, Qt.AlignmentFlag.AlignCenter, text)
