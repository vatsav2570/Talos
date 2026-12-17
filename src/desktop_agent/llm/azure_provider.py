"""Azure OpenAI provider (Responses API and Chat Completions).

* v1 API (``AZURE_OPENAI_API_VERSION`` empty): official ``OpenAI`` client against
  ``https://<resource>.openai.azure.com/openai/v1/``.
* Versioned API (api version set): official ``AzureOpenAI`` client.

The deployment name is passed as ``model``. Nothing here assumes what a given deployment
supports; use :mod:`desktop_agent.llm.capabilities` to probe it.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import openai

from ..utils.logging import get_logger, redact, register_secret
from .base import (
    LLMAuthError,
    LLMBadResponse,
    LLMDeploymentNotFound,
    LLMError,
    LLMMessage,
    LLMNotConfigured,
    LLMProvider,
    LLMRateLimitError,
    LLMResponse,
    LLMTimeoutError,
    LLMTransientError,
    LLMUnsupportedError,
)

log = get_logger("azure")


@dataclass
class AzureConfig:
    endpoint: str
    api_key: str
    deployment: str
    api_mode: str = "responses"  # responses | chat
    api_version: str = ""
    timeout: float = 60.0
    max_retries: int = 3

    @classmethod
    def from_settings(cls, settings, deployment: str | None = None) -> AzureConfig:
        return cls(
            endpoint=settings.azure_openai_endpoint,
            api_key=settings.api_key,
            deployment=deployment or settings.azure_openai_deployment,
            api_mode=settings.azure_openai_api_mode,
            api_version=settings.azure_openai_api_version,
            timeout=settings.llm_timeout_seconds,
            max_retries=settings.max_llm_retries,
        )

    def v1_base_url(self) -> str:
        return self.endpoint.rstrip("/") + "/openai/v1/"


def build_client(config: AzureConfig) -> Any:
    """Create the right official client; ``max_retries=0`` because we run our own backoff."""
    if not config.endpoint or not config.api_key:
        raise LLMNotConfigured("Azure endpoint and API key must be configured (see .env.example).")
    register_secret(config.api_key)
    if config.api_version:
        return openai.AzureOpenAI(
            azure_endpoint=config.endpoint.rstrip("/"),
            api_key=config.api_key,
            api_version=config.api_version,
            timeout=config.timeout,
            max_retries=0,
        )
    return openai.OpenAI(
        base_url=config.v1_base_url(), api_key=config.api_key, timeout=config.timeout, max_retries=0
    )


def translate_error(exc: Exception) -> LLMError:
    """Map SDK exceptions to our taxonomy (messages are redacted)."""
    text = redact(str(exc))[:500]
    if isinstance(exc, openai.AuthenticationError | openai.PermissionDeniedError):
        return LLMAuthError(
            f"Azure rejected the credentials ({text}). Check AZURE_OPENAI_API_KEY and endpoint."
        )
    if isinstance(exc, openai.NotFoundError):
        return LLMDeploymentNotFound(
            f"Deployment or API route not found ({text}). Check AZURE_OPENAI_DEPLOYMENT, the endpoint, "
            "and that the API mode/version is supported by your resource."
        )
    if isinstance(exc, openai.RateLimitError):
        retry_after = None
        try:
            retry_after = float(exc.response.headers.get("retry-after", ""))
        except (AttributeError, ValueError, TypeError):
            pass
        return LLMRateLimitError(f"Rate limited ({text})", retry_after)
    if isinstance(exc, openai.APITimeoutError):
        return LLMTimeoutError("Azure OpenAI request timed out")
    if isinstance(exc, openai.APIConnectionError):
        return LLMTransientError(f"Cannot reach Azure OpenAI ({text})")
    if isinstance(exc, openai.InternalServerError):
        return LLMTransientError(f"Azure OpenAI server error ({text})")
    if isinstance(exc, openai.BadRequestError | openai.UnprocessableEntityError):
        return LLMUnsupportedError(f"Request rejected by the deployment ({text})")
    if isinstance(exc, openai.APIStatusError):
        if exc.status_code in (408, 409, 429) or exc.status_code >= 500:
            return LLMTransientError(f"Azure OpenAI HTTP {exc.status_code} ({text})")
        return LLMUnsupportedError(f"Azure OpenAI HTTP {exc.status_code} ({text})")
    return LLMError(f"Unexpected LLM failure: {text}")


class AzureOpenAIProvider(LLMProvider):
    name = "azure-openai"

    def __init__(
        self,
        config: AzureConfig,
        client: Any = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not config.deployment:
            raise LLMNotConfigured("AZURE_OPENAI_DEPLOYMENT is not set.")
        self.config = config
        self._client = client or build_client(config)
        self._sleep = sleep
        self._json_mode_ok = True
        self.calls = 0

    @property
    def deployment(self) -> str:
        return self.config.deployment

    # --- request construction -------------------------------------------------
    @staticmethod
    def _chat_messages(messages: list[LLMMessage]) -> list[dict]:
        out = []
        for m in messages:
            if m.images:
                content: list[dict] = [{"type": "text", "text": m.content}]
                content += [{"type": "image_url", "image_url": {"url": uri}} for uri in m.images]
            else:
                content = m.content  # type: ignore[assignment]
            out.append({"role": m.role, "content": content})
        return out

    @staticmethod
    def _responses_input(messages: list[LLMMessage]) -> list[dict]:
        out = []
        for m in messages:
            text_type = "output_text" if m.role == "assistant" else "input_text"
            content: list[dict] = [{"type": text_type, "text": m.content}]
            if m.role != "assistant":
                content += [{"type": "input_image", "image_url": uri} for uri in m.images]
            out.append({"role": m.role, "content": content})
        return out

    def _request(self, messages: list[LLMMessage], json_mode: bool) -> tuple[str, dict]:
        use_json = json_mode and self._json_mode_ok
        if self.config.api_mode == "chat":
            kwargs: dict[str, Any] = {
                "model": self.config.deployment,
                "messages": self._chat_messages(messages),
            }
            if use_json:
                kwargs["response_format"] = {"type": "json_object"}
            resp = self._client.chat.completions.create(**kwargs)
            if not resp.choices:
                raise LLMBadResponse("model returned no choices")
            choice = resp.choices[0].message
            if getattr(choice, "refusal", None):
                raise LLMBadResponse(f"model refused: {redact(choice.refusal)[:200]}")
            return (choice.content or ""), _usage(resp)
        kwargs = {"model": self.config.deployment, "input": self._responses_input(messages)}
        if use_json:
            kwargs["text"] = {"format": {"type": "json_object"}}
        resp = self._client.responses.create(**kwargs)
        return _responses_text(resp), _usage(resp)

    # --- public ------------------------------------------------------------------
    def complete(
        self,
        messages: list[LLMMessage],
        *,
        json_mode: bool = False,
        purpose: str = "",
        cancel: Any = None,
    ) -> LLMResponse:
        attempts = self.config.max_retries + 1
        last: LLMError | None = None
        for attempt in range(attempts):
            if cancel is not None:
                cancel.checkpoint()
            started = time.perf_counter()
            try:
                self.calls += 1
                text, usage = self._request(messages, json_mode)
                if not text.strip():
                    raise LLMBadResponse("model returned empty text")
                latency = (time.perf_counter() - started) * 1000
                log.debug("%s call ok in %.0f ms (%s)", purpose or "llm", latency, usage)
                return LLMResponse(text=text, latency_ms=latency, usage=usage)
            except LLMError as exc:
                error = exc
            except Exception as exc:  # noqa: BLE001 - map SDK errors; never leak keys
                if isinstance(exc, KeyboardInterrupt):
                    raise
                error = translate_error(exc)
            # JSON mode unsupported by this deployment/API: degrade to prompt-only JSON once.
            if isinstance(error, LLMUnsupportedError) and json_mode and self._json_mode_ok:
                lowered = str(error).lower()
                if "response_format" in lowered or "json" in lowered or "text.format" in lowered:
                    log.warning("deployment rejected JSON mode; falling back to prompt-only JSON")
                    self._json_mode_ok = False
                    continue
            last = error
            if not error.retryable or attempt == attempts - 1:
                raise error
            delay = min(30.0, 1.0 * 2**attempt) + random.uniform(0, 0.4)
            if isinstance(error, LLMRateLimitError) and error.retry_after:
                delay = max(delay, min(error.retry_after, 60.0))
            log.warning(
                "transient LLM error (%s); retry %d/%d in %.1fs",
                type(error).__name__,
                attempt + 1,
                attempts - 1,
                delay,
            )
            if cancel is not None:
                cancel.sleep(delay)
            else:
                self._sleep(delay)
        raise last or LLMError("LLM call failed")


def _usage(resp: Any) -> dict:
    usage = getattr(resp, "usage", None)
    if usage is None:
        return {}
    try:
        return usage.model_dump()
    except AttributeError:
        return dict(usage) if isinstance(usage, dict) else {}


def _responses_text(resp: Any) -> str:
    text = getattr(resp, "output_text", None)
    if text:
        return text
    parts: list[str] = []
    for item in getattr(resp, "output", None) or []:
        for content in getattr(item, "content", None) or []:
            if getattr(content, "type", "") == "output_text":
                parts.append(getattr(content, "text", ""))
            elif getattr(content, "type", "") == "refusal":
                raise LLMBadResponse(f"model refused: {redact(getattr(content, 'refusal', ''))[:200]}")
    return "".join(parts)
