"""Reusable desktop tool registry (shared by the agent, tests and the MCP adapter)."""

from __future__ import annotations

import time
from typing import Any

from pydantic import ValidationError

from ..execution.cancellation import TaskCancelled, UserIntervention
from ..utils.logging import get_logger, redact
from .models import ToolResult, ToolSpec

log = get_logger("tools")


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"duplicate tool {spec.name}")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools)

    def specs(self) -> list[ToolSpec]:
        return list(self._tools.values())

    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "name": s.name,
                "description": s.description,
                "category": s.category,
                "input_schema": s.json_schema(),
            }
            for s in self._tools.values()
        ]

    def call(self, name: str, arguments: dict[str, Any] | None = None) -> ToolResult:
        """Validate arguments, run the tool, and convert every failure into a structured result."""
        spec = self._tools.get(name)
        if spec is None:
            return ToolResult(ok=False, message=f"unknown tool '{name}'")
        started = time.perf_counter()
        try:
            args = spec.args_model.model_validate(arguments or {})
        except ValidationError as exc:
            return ToolResult(
                ok=False, message=f"invalid arguments: {redact(exc.errors(include_url=False))}"[:600]
            )
        try:
            result = spec.handler(args)
        except TaskCancelled as exc:
            result = ToolResult(ok=False, message=f"cancelled: {exc}")
        except UserIntervention as exc:
            result = ToolResult(ok=False, message=f"paused for user intervention: {exc}")
        except Exception as exc:  # noqa: BLE001 - tools must never raise into the caller
            log.exception("tool %s failed", name)
            result = ToolResult(ok=False, message=f"{type(exc).__name__}: {redact(exc)}"[:600])
        log.debug("tool %s ok=%s in %.0f ms", name, result.ok, (time.perf_counter() - started) * 1000)
        return result
