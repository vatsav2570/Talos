"""History tab: previous tasks stored locally; the user can delete them."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..storage.task_repository import TaskRepository

COLUMNS = ["Instruction", "Started", "Completed", "Steps", "Status", "Duration", "Summary"]


def _parse(ts: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(ts) if ts else None
    except ValueError:
        return None


def _local(ts: str | None) -> str:
    dt = _parse(ts)
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S") if dt else ""


def _duration(row) -> str:
    start, end = _parse(row["started_at"]), _parse(row["completed_at"])
    if not (start and end):
        return ""
    seconds = int((end - start).total_seconds())
    return f"{seconds // 60}m {seconds % 60:02d}s"


class HistoryPage(QWidget):
    def __init__(self, repo: TaskRepository) -> None:
        super().__init__()
        self.repo = repo
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(160)
        refresh, delete, clear = (
            QPushButton("Refresh"),
            QPushButton("Delete selected"),
            QPushButton("Delete all history"),
        )
        buttons = QHBoxLayout()
        for b in (refresh, delete, clear):
            buttons.addWidget(b)
        buttons.addStretch()
        layout = QVBoxLayout(self)
        layout.addLayout(buttons)
        layout.addWidget(self.table)
        layout.addWidget(self.detail)
        refresh.clicked.connect(self.reload)
        delete.clicked.connect(self.delete_selected)
        clear.clicked.connect(self.clear_all)
        self.table.itemSelectionChanged.connect(self.show_detail)
        self.reload()

    def reload(self) -> None:
        rows = self.repo.list_tasks()
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            values = [
                row["instruction"],
                _local(row["started_at"]),
                _local(row["completed_at"]),
                str(row["total_steps"]),
                row["status"],
                _duration(row),
                row["final_summary"] or row["error_message"] or "",
            ]
            for j, text in enumerate(values):
                item = QTableWidgetItem(text)
                if j == 0:
                    item.setData(Qt.ItemDataRole.UserRole, row["id"])
                self.table.setItem(i, j, item)
        self.detail.clear()

    def _selected_id(self) -> str | None:
        items = self.table.selectedItems()
        return self.table.item(items[0].row(), 0).data(Qt.ItemDataRole.UserRole) if items else None

    def show_detail(self) -> None:
        task_id = self._selected_id()
        if not task_id:
            return
        lines = [
            f"{a['step_number']:>3}. {a['action_type']:<18} {a['action_description']}  [{a['execution_status']}, {a['verification_status']}]"
            for a in self.repo.list_actions(task_id)
        ]
        self.detail.setPlainText("\n".join(lines) or "(no recorded actions)")

    def delete_selected(self) -> None:
        task_id = self._selected_id()
        if task_id:
            self.repo.delete_task(task_id)
            self.reload()

    def clear_all(self) -> None:
        if (
            QMessageBox.question(self, "Delete history", "Delete ALL task history? This cannot be undone.")
            == QMessageBox.StandardButton.Yes
        ):
            self.repo.clear_history()
            self.reload()
