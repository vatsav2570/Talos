"""Connection test and capability detection for an Azure OpenAI deployment."""

from __future__ import annotations

import io
import json
import socket
from dataclasses import dataclass, field
from urllib.parse import urlparse

from PIL import Image

from ..perception.image_utils import encode_data_uri
from ..utils.logging import redact
from .azure_provider import AzureConfig, AzureOpenAIProvider, translate_error
from .base import (
    LLMAuthError,
    LLMDeploymentNotFound,
    LLMError,
    LLMMessage,
    LLMProvider,
    LLMUnsupportedError,
    extract_json,
)
from .ollama_provider import OllamaConfig, normalize_ollama_url


@dataclass
class CheckResult:
    name: str
    ok: bool | None  # None = not checked
    detail: str = ""


@dataclass
class CapabilityReport:
    checks: list[CheckResult] = field(default_factory=list)
    supports_images: bool = False
    supports_structured_output: bool = False
    supports_tool_calling: bool = False
    vision_provider_needed: bool = False
    vision_hint: str = "set AZURE_OPENAI_VISION_DEPLOYMENT to enable visual grounding."

    def add(self, name: str, ok: bool | None, detail: str = "") -> CheckResult:
        result = CheckResult(name, ok, detail)
        self.checks.append(result)
        return result

    @property
    def usable(self) -> bool:
        required = {"Endpoint connectivity", "Authentication", "Deployment accessible", "Text generation"}
        return all(c.ok for c in self.checks if c.name in required)

    def format(self) -> str:
        icon = {True: "PASS", False: "FAIL", None: "SKIP"}
        lines = [f"[{icon[c.ok]}] {c.name}" + (f" - {c.detail}" if c.detail else "") for c in self.checks]
        if self.usable and not self.supports_images:
            lines.append(
                "NOTE: no image input available. The agent will run in text-only mode using UI Automation "
                f"observations; {self.vision_hint}"
            )
        return "\n".join(lines)


def _probe_image() -> str:
    """A 96x96 solid red square: trivial for any vision model, tiny to transmit."""
    img = Image.new("RGB", (96, 96), (220, 20, 20))
    return encode_data_uri(img, fmt="PNG")


def _tcp_check(endpoint: str) -> tuple[bool, str]:
    parsed = urlparse(endpoint)
    host = parsed.hostname
    if not host:
        return False, "endpoint is not a valid URL"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=6):
            return True, f"reached {host}:{port}"
    except OSError as exc:
        return False, f"cannot connect to {host}:{port} ({exc})"


def detect_capabilities(
    provider: LLMProvider,
    config: AzureConfig | OllamaConfig | None = None,
    vision_provider: LLMProvider | None = None,
    *,
    check_network: bool = True,
) -> CapabilityReport:
    """Run the real checks. Every result reflects an actual request, never an assumption."""
    is_ollama = getattr(provider, "name", "") == "ollama" or isinstance(config, OllamaConfig)
    report = CapabilityReport(
        vision_hint=(
            "select a vision-capable Ollama model to enable visual grounding."
            if is_ollama
            else "set AZURE_OPENAI_VISION_DEPLOYMENT to enable visual grounding."
        )
    )

    if config is not None and check_network:
        endpoint = (
            normalize_ollama_url(config.base_url) if isinstance(config, OllamaConfig) else config.endpoint
        )
        ok, detail = _tcp_check(endpoint)
        report.add("Endpoint connectivity", ok, detail)
        if not ok:
            for name in ("Authentication", "Deployment accessible", "Text generation"):
                report.add(name, None, "skipped")
            return report
    else:
        report.add("Endpoint connectivity", True, "not checked separately")

    # 2-4: one tiny text request answers connectivity/auth/deployment/text.
    try:
        reply = provider.complete(
            [LLMMessage("user", "Reply with the single word: OK")], purpose="probe-text"
        )
        report.add("Authentication", True, "not required (local)" if is_ollama else "credentials accepted")
        report.add("Deployment accessible", True, getattr(provider, "deployment", ""))
        report.add("Text generation", bool(reply.text.strip()), f"{reply.latency_ms:.0f} ms")
    except LLMAuthError as exc:
        report.add("Authentication", False, str(exc))
        report.add("Deployment accessible", None, "unknown until authentication succeeds")
        report.add("Text generation", None, "skipped")
        return report
    except LLMDeploymentNotFound as exc:
        report.add("Authentication", True, "credentials accepted")
        report.add("Deployment accessible", False, str(exc))
        report.add("Text generation", None, "skipped")
        return report
    except LLMError as exc:
        report.add("Authentication", None, "could not be determined")
        report.add("Deployment accessible", None, "could not be determined")
        report.add("Text generation", False, redact(str(exc)))
        return report

    # 5: image input
    report.supports_images = _probe_images(provider, report, "Image input (main deployment)")
    if not report.supports_images:
        report.vision_provider_needed = True
        if vision_provider is not None:
            vision_ok = _probe_images(vision_provider, report, "Image input (vision deployment)")
            report.supports_images = vision_ok
        elif not is_ollama:
            report.add(
                "Image input (vision deployment)", None, "AZURE_OPENAI_VISION_DEPLOYMENT not configured"
            )

    # 6: structured output
    try:
        out = provider.complete(
            [
                LLMMessage("system", "Answer in JSON."),
                LLMMessage("user", 'Return a JSON object {"ok": true, "n": 3}.'),
            ],
            json_mode=True,
            purpose="probe-json",
        )
        parsed = extract_json(out.text)
        report.supports_structured_output = isinstance(parsed, dict) and parsed.get("ok") is True
        report.add("Structured output (JSON)", report.supports_structured_output, "")
    except LLMError as exc:
        report.add("Structured output (JSON)", False, redact(str(exc))[:200])

    # 7: tool calling (only informational; the agent uses structured JSON actions)
    report.supports_tool_calling = _probe_tools(provider, report)
    return report


def _probe_images(provider: LLMProvider, report: CapabilityReport, label: str) -> bool:
    try:
        out = provider.complete(
            [
                LLMMessage(
                    "user", "What is the dominant colour of this image? One word.", images=[_probe_image()]
                )
            ],
            purpose="probe-image",
        )
        ok = "red" in out.text.lower()
        report.add(label, ok, "" if ok else f"unexpected answer: {out.text[:60]!r}")
        return ok
    except LLMUnsupportedError as exc:
        report.add(label, False, f"images rejected: {redact(str(exc))[:160]}")
    except LLMError as exc:
        report.add(label, False, redact(str(exc))[:160])
    return False


def _probe_tools(provider: LLMProvider, report: CapabilityReport) -> bool:
    if not isinstance(provider, AzureOpenAIProvider):
        report.add("Tool calling", None, "not applicable")
        return False
    tool = {
        "name": "get_number",
        "description": "Return a number",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    }
    try:
        client, model = provider._client, provider.config.deployment  # noqa: SLF001
        if provider.config.api_mode == "chat":
            resp = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": "Call the get_number tool."}],
                tools=[{"type": "function", "function": tool}],
                tool_choice="required",
            )
            ok = bool(resp.choices and resp.choices[0].message.tool_calls)
        else:
            resp = client.responses.create(
                model=model,
                input="Call the get_number tool.",
                tools=[{"type": "function", **tool}],
                tool_choice="required",
            )
            ok = any(getattr(item, "type", "") == "function_call" for item in resp.output)
        report.add("Tool calling", ok, "informational: the agent uses structured JSON actions")
        return ok
    except Exception as exc:  # noqa: BLE001
        err = translate_error(exc)
        report.add("Tool calling", False, redact(str(err))[:160])
        return False


def report_as_json(report: CapabilityReport) -> str:
    return json.dumps(
        {
            "usable": report.usable,
            "images": report.supports_images,
            "structured": report.supports_structured_output,
            "tools": report.supports_tool_calling,
            "checks": [c.__dict__ for c in report.checks],
        },
        indent=2,
    )


# silence unused import warning for tooling that inspects io usage
_ = io
