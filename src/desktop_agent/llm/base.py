"""Provider-independent LLM interface and structured-output helper."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from pydantic import TypeAdapter, ValidationError

from ..utils.logging import get_logger, redact

log = get_logger("llm")


class LLMError(Exception):
    """Base class. ``retryable`` tells the retry loop whether trying again can help."""

    retryable = False


class LLMAuthError(LLMError):
    """401/403: never retried."""


class LLMDeploymentNotFound(LLMError):
    pass


class LLMUnsupportedError(LLMError):
    """The deployment / API mode rejected a feature (images, response_format, ...)."""


class LLMRateLimitError(LLMError):
    retryable = True

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class LLMTransientError(LLMError):
    retryable = True


class LLMTimeoutError(LLMTransientError):
    pass


class LLMBadResponse(LLMError):
    """Empty / unparsable output."""


class LLMNotConfigured(LLMError):
    pass


@dataclass
class LLMMessage:
    role: str  # system | user | assistant
    content: str
    images: list[str] = field(default_factory=list)  # data: URIs


@dataclass
class LLMResponse:
    text: str
    latency_ms: float = 0.0
    usage: dict[str, Any] = field(default_factory=dict)
    response_id: str | None = None


class LLMProvider(ABC):
    name = "llm"

    @abstractmethod
    def complete(
        self,
        messages: list[LLMMessage],
        *,
        json_mode: bool = False,
        purpose: str = "",
        cancel: Any = None,
    ) -> LLMResponse: ...


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def extract_json(text: str) -> Any:
    """Parse JSON from model output, tolerating code fences and surrounding prose."""
    stripped = text.strip()
    candidates = [stripped]
    fenced = _FENCE.search(stripped)
    if fenced:
        candidates.insert(0, fenced.group(1).strip())
    start, end = stripped.find("{"), stripped.rfind("}")
    if start != -1 and end > start:
        candidates.append(stripped[start : end + 1])
    last_error: Exception | None = None
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_error = exc
    raise LLMBadResponse(f"no valid JSON in model output: {last_error}")


def generate_structured(
    provider: LLMProvider,
    messages: list[LLMMessage],
    adapter: TypeAdapter,
    *,
    repair_attempts: int = 2,
    purpose: str = "",
    cancel: Any = None,
) -> tuple[Any, LLMResponse]:
    """Call the model and validate the answer; ask it to repair malformed output a few times.

    Nothing is ever executed from an answer that fails validation.
    """
    convo = list(messages)
    last_error = ""
    for attempt in range(repair_attempts + 1):
        response = provider.complete(convo, json_mode=True, purpose=purpose, cancel=cancel)
        try:
            return adapter.validate_python(extract_json(response.text)), response
        except (ValidationError, LLMBadResponse, TypeError) as exc:
            last_error = redact(str(exc))[:800]
            log.warning("invalid structured output (attempt %d): %s", attempt + 1, last_error[:300])
            convo = convo + [
                LLMMessage("assistant", response.text[:2000]),
                LLMMessage(
                    "user",
                    "Your previous reply was not valid. Problems:\n"
                    f"{last_error}\nReply again with ONLY one valid JSON object that follows the schema.",
                ),
            ]
    raise LLMBadResponse(f"model did not return a valid structured answer: {last_error}")
