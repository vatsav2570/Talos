"""Typed tool definitions and results."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field


class ToolResult(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    ok: bool
    message: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
    image: Image.Image | None = Field(default=None, exclude=True)  # never serialised into logs/JSON
    terminal: bool = False  # report_task_complete / report_task_failure

    def as_text(self) -> str:
        import json

        return json.dumps({"ok": self.ok, "message": self.message, **self.data}, default=str)


@dataclass
class ToolSpec:
    name: str
    description: str
    args_model: type[BaseModel]
    handler: Callable[[BaseModel], ToolResult]
    category: str = "action"  # observation | mouse | keyboard | window | utility
    mutating: bool = True  # may change desktop state (goes through safety pipeline)
    timeout_s: float = 60.0
    tags: list[str] = field(default_factory=list)

    def json_schema(self) -> dict:
        return self.args_model.model_json_schema()
