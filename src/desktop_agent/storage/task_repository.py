"""Task history and non-secret preferences.

Never stored: API keys, passwords, one-time codes, screenshots, typed secrets, clipboard
contents. Free text is passed through :func:`sanitize` first.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta

from ..safety.policy import looks_like_pii, looks_like_secret
from ..utils.logging import redact
from .database import Database

SECRET_SETTING = re.compile(r"api[_-]?key|secret|passw|token|credential", re.I)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def sanitize(text: str | None, limit: int = 500) -> str:
    """Redact credentials and obviously sensitive numbers from free text before persisting."""
    if not text:
        return ""
    cleaned = redact(text)
    if looks_like_secret(cleaned) or looks_like_pii(cleaned):
        return "[sensitive content omitted]"
    return cleaned[:limit]


class TaskRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    # --- tasks -----------------------------------------------------------------
    def create_task(self, instruction: str) -> str:
        task_id = uuid.uuid4().hex[:12]
        self.db.connection().execute(
            "INSERT INTO tasks (id, instruction, status, created_at, started_at) VALUES (?, ?, 'running', ?, ?)",
            (task_id, sanitize(instruction, 2000), _now(), _now()),
        )
        return task_id

    def finish_task(
        self, task_id: str, status: str, total_steps: int, summary: str = "", error: str = ""
    ) -> None:
        self.db.connection().execute(
            "UPDATE tasks SET status=?, completed_at=?, total_steps=?, final_summary=?, error_message=? WHERE id=?",
            (status, _now(), total_steps, sanitize(summary, 2000), sanitize(error, 1000), task_id),
        )

    def get_task(self, task_id: str):
        return self.db.connection().execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()

    def list_tasks(self, limit: int = 200):
        return (
            self.db.connection()
            .execute("SELECT * FROM tasks ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,))
            .fetchall()
        )

    def delete_task(self, task_id: str) -> None:
        self.db.connection().execute("DELETE FROM tasks WHERE id=?", (task_id,))

    def clear_history(self) -> int:
        cur = self.db.connection().execute("DELETE FROM tasks")
        return cur.rowcount

    def purge_older_than(self, days: int) -> int:
        if days <= 0:
            return 0
        cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
        cur = self.db.connection().execute(
            "DELETE FROM tasks WHERE created_at < ? AND status != 'running'", (cutoff,)
        )
        return cur.rowcount

    # --- actions ---------------------------------------------------------------
    def add_action(
        self,
        task_id: str,
        step: int,
        action_type: str,
        description: str,
        execution_status: str,
        verification_status: str,
        duration_ms: int,
    ) -> None:
        self.db.connection().execute(
            "INSERT INTO actions (task_id, step_number, action_type, action_description, execution_status,"
            " verification_status, duration_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                task_id,
                step,
                action_type,
                sanitize(description, 300),
                execution_status,
                verification_status,
                duration_ms,
                _now(),
            ),
        )

    def list_actions(self, task_id: str):
        return (
            self.db.connection()
            .execute("SELECT * FROM actions WHERE task_id=? ORDER BY step_number, id", (task_id,))
            .fetchall()
        )

    # --- settings (never secrets) -------------------------------------------------
    def set_setting(self, key: str, value: str) -> None:
        if SECRET_SETTING.search(key):
            raise ValueError(f"refusing to persist secret-like setting '{key}'")
        self.db.connection().execute(
            "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, value, _now()),
        )

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self.db.connection().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def all_settings(self) -> dict[str, str]:
        return {r["key"]: r["value"] for r in self.db.connection().execute("SELECT key, value FROM settings")}
