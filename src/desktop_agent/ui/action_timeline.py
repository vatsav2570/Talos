"""Live action timeline (time / action / outcome)."""

from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget, QTableWidgetItem

from .theme import ERR, MUTED, OK, WARN

_OUTCOME_COLORS = {
    "verified": OK,
    "done": OK,
    "FAILED": ERR,
    "failed": ERR,
    "blocked": ERR,
    "denied": ERR,
    "waiting": WARN,
    "paused": WARN,
    "unconfirmed": WARN,
    "invalidated": WARN,
}


class ActionTimeline(QTableWidget):
    def __init__(self) -> None:
        super().__init__(0, 3)
        self.setHorizontalHeaderLabels(["Time", "Action", "Outcome"])
        self.verticalHeader().setVisible(False)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setAlternatingRowColors(True)
        self.setWordWrap(True)
        header = self.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

    def add(self, text: str, outcome: str = "", timestamp: float | None = None) -> None:
        row = self.rowCount()
        self.insertRow(row)
        clock = time.strftime("%H:%M:%S", time.localtime(timestamp or time.time()))
        self.setItem(row, 0, QTableWidgetItem(clock))
        self.setItem(row, 1, QTableWidgetItem(text))
        item = QTableWidgetItem(outcome)
        key = outcome.split(" ")[0].split(":")[0]
        item.setForeground(QColor(_OUTCOME_COLORS.get(key, MUTED)))
        item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.setItem(row, 2, item)
        self.resizeRowToContents(row)
        self.scrollToBottom()

    def reset(self) -> None:
        self.setRowCount(0)
