"""Adapter between MCP tool calls and the shared desktop tool registry.

It adds nothing to the safety model and removes nothing from it: every state-changing call goes
through ``ToolRegistry`` -> ``DesktopRuntime.run_action`` (validation, policy, approval, execution),
and the machine-wide control lock stops it competing with the GUI application for the cursor.
"""

from __future__ import annotations

import ctypes
import json
from typing import Any

from ..execution.control_lock import ControlLock, DesktopBusy
from ..perception.image_utils import to_png_bytes
from ..safety.approvals import ApprovalDecision, ApprovalRequest
from ..tools.registry import ToolRegistry


def messagebox_approval(request: ApprovalRequest) -> ApprovalDecision:
    """Native Yes/No prompt (default = No) used when the MCP server runs without the GUI."""
    lines = [
        "An MCP client asked Desktop AI Agent to perform a consequential action:",
        "",
        f"Action: {request.description}",
        f"Target: {request.target}",
        f"Window: {request.window}",
        f"Risk: {request.risk}",
        *[f"- {r}" for r in request.reasons],
        *[f"{k}: {v}" for k, v in request.details.items()],
        "",
        "Allow this exact action?",
    ]
    MB_YESNO, MB_ICONWARNING, MB_DEFBUTTON2, MB_SETFOREGROUND, MB_TOPMOST = 0x4, 0x30, 0x100, 0x10000, 0x40000
    answer = ctypes.windll.user32.MessageBoxW(
        0,
        "\n".join(lines),
        "Desktop AI Agent - approval required",
        MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_SETFOREGROUND | MB_TOPMOST,
    )
    return ApprovalDecision(answer == 6, request.binding, "native prompt")  # IDYES == 6


class McpDesktopAdapter:
    def __init__(self, registry: ToolRegistry, lock: ControlLock, stop_callback=None) -> None:
        self.registry = registry
        self.lock = lock
        self.stop_callback = stop_callback

    def call(self, name: str, arguments: dict[str, Any] | None = None) -> list[Any]:
        """Run a tool and return MCP content: a JSON text block plus an image when available."""
        from mcp.server.fastmcp import Image

        spec = self.registry.get(name)
        if spec is None:
            return [json.dumps({"ok": False, "message": f"unknown tool {name}"})]
        try:
            if spec.mutating:
                with self.lock.hold(timeout=2.0):
                    result = self.registry.call(name, arguments)
            else:
                result = self.registry.call(name, arguments)
        except DesktopBusy as exc:
            return [json.dumps({"ok": False, "message": str(exc), "busy": True})]
        content: list[Any] = [result.as_text()]
        if result.image is not None:
            content.append(Image(data=to_png_bytes(result.image), format="png"))
        return content

    def stop(self) -> str:
        if self.stop_callback:
            self.stop_callback()
        return json.dumps(
            {"ok": True, "message": "stop requested; all pending desktop actions are cancelled"}
        )
