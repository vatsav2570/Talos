"""Ollama local/offline LLM provider using the native Ollama HTTP API."""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from ..utils.logging import get_logger, redact
from .base import (
    LLMBadResponse,
    LLMDeploymentNotFound,
    LLMError,
    LLMMessage,
    LLMNotConfigured,
    LLMProvider,
    LLMResponse,
    LLMTimeoutError,
    LLMTransientError,
    LLMUnsupportedError,
)

log = get_logger("ollama")


def normalize_ollama_url(url: str) -> str:
    """Normalise and validate an Ollama server base URL (e.g. ``http://localhost:11434``)."""
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        raise LLMNotConfigured("Ollama URL is not configured.")
    if "://" not in cleaned:
        cleaned = f"http://{cleaned}"
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise LLMNotConfigured(f"Invalid Ollama URL: {url!r}")
    return cleaned


def _extract_error_detail(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict) and data.get("error"):
            return str(data["error"])
    except Exception:  # noqa: BLE001
        pass
    return resp.text[:300] if resp.text else f"HTTP {resp.status_code}"


def list_ollama_models(
    base_url: str,
    timeout: float = 5.0,
    client: httpx.Client | None = None,
) -> list[str]:
    """Fetch available model names from an Ollama server via ``GET /api/tags``."""
    url = normalize_ollama_url(base_url)
    owns_client = client is None
    http = client or httpx.Client(timeout=timeout)
    try:
        resp = http.get(f"{url}/api/tags", timeout=timeout)
    except httpx.TimeoutException as exc:
        raise LLMTimeoutError(f"Timed out connecting to Ollama at {url}") from exc
    except httpx.RequestError as exc:
        raise LLMTransientError(f"Cannot reach Ollama at {url}: {redact(exc)}") from exc
    finally:
        if owns_client:
            http.close()

    if resp.status_code >= 400:
        detail = redact(_extract_error_detail(resp))[:300]
        raise LLMError(f"Ollama returned HTTP {resp.status_code} while listing models ({detail}).")

    try:
        payload = resp.json()
    except ValueError as exc:
        raise LLMBadResponse(f"Ollama returned invalid JSON from /api/tags: {exc}") from exc

    raw_models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(raw_models, list):
        raise LLMBadResponse("Ollama /api/tags response did not include a 'models' list.")

    names: list[str] = []
    seen: set[str] = set()
    for item in raw_models:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("model") or "").strip()
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def _strip_data_uri(uri: str) -> str:
    if uri.startswith("data:") and "," in uri:
        return uri.split(",", 1)[1]
    return uri


@dataclass
class OllamaConfig:
    base_url: str
    model: str
    timeout: float = 60.0
    max_retries: int = 3

    @classmethod
    def from_settings(cls, settings: Any, model: str | None = None) -> OllamaConfig:
        return cls(
            base_url=settings.ollama_base_url,
            model=model or settings.ollama_model,
            timeout=settings.llm_timeout_seconds,
            max_retries=settings.max_llm_retries,
        )


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(
        self,
        config: OllamaConfig,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._base_url = normalize_ollama_url(config.base_url)
        if not (config.model or "").strip():
            raise LLMNotConfigured("Ollama model is not selected.")
        self.config = config
        self._client = client or httpx.Client(timeout=config.timeout)
        self._sleep = sleep
        self._json_mode_ok = True
        self.calls = 0

    @property
    def deployment(self) -> str:
        return self.config.model

    @staticmethod
    def _chat_messages(messages: list[LLMMessage]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for m in messages:
            entry: dict[str, Any] = {"role": m.role, "content": m.content}
            if m.images:
                entry["images"] = [_strip_data_uri(uri) for uri in m.images]
            out.append(entry)
        return out

    def _request(self, messages: list[LLMMessage], json_mode: bool) -> tuple[str, dict[str, Any]]:
        use_json = json_mode and self._json_mode_ok
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": self._chat_messages(messages),
            "stream": False,
        }
        if use_json:
            payload["format"] = "json"

        try:
            resp = self._client.post(
                f"{self._base_url}/api/chat", json=payload, timeout=self.config.timeout
            )
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError("Ollama request timed out") from exc
        except httpx.RequestError as exc:
            raise LLMTransientError(f"Cannot reach Ollama at {self._base_url} ({redact(exc)[:300]})") from exc

        if resp.status_code == 404:
            detail = redact(_extract_error_detail(resp))[:300]
            raise LLMDeploymentNotFound(
                f"Ollama model '{self.config.model}' not found ({detail}). Check the selected model."
            )
        if resp.status_code in (400, 422):
            detail = redact(_extract_error_detail(resp))[:300]
            has_images = any(m.images for m in messages)
            if has_images and "image" not in detail.lower() and "vision" not in detail.lower():
                detail = f"{detail} (images may not be supported by this model)"
            raise LLMUnsupportedError(f"Ollama rejected the request ({detail})")
        if resp.status_code in (408, 429) or resp.status_code >= 500:
            detail = redact(_extract_error_detail(resp))[:300]
            raise LLMTransientError(f"Ollama HTTP {resp.status_code} ({detail})")
        if resp.status_code >= 400:
            detail = redact(_extract_error_detail(resp))[:300]
            raise LLMUnsupportedError(f"Ollama HTTP {resp.status_code} ({detail})")

        try:
            data = resp.json()
        except ValueError as exc:
            raise LLMBadResponse(f"Ollama returned invalid JSON: {exc}") from exc

        message = data.get("message") if isinstance(data, dict) else None
        text = str(message.get("content", "")) if isinstance(message, dict) else ""
        usage = {
            k: data[k]
            for k in ("prompt_eval_count", "eval_count", "total_duration")
            if isinstance(data, dict) and k in data
        }
        return text, usage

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
                log.debug("%s call ok in %.0f ms (%s)", purpose or "ollama", latency, usage)
                return LLMResponse(text=text, latency_ms=latency, usage=usage)
            except LLMError as exc:
                error = exc
            # JSON format unsupported by this model/server: degrade to prompt-only JSON once.
            if isinstance(error, LLMUnsupportedError) and json_mode and self._json_mode_ok:
                lowered = str(error).lower()
                if "format" in lowered or "json" in lowered:
                    log.warning("Ollama model rejected JSON format; falling back to prompt-only JSON")
                    self._json_mode_ok = False
                    continue
            last = error
            if not error.retryable or attempt == attempts - 1:
                raise error
            delay = min(30.0, 1.0 * 2**attempt) + random.uniform(0, 0.4)
            log.warning(
                "transient Ollama error (%s); retry %d/%d in %.1fs",
                type(error).__name__,
                attempt + 1,
                attempts - 1,
                delay,
            )
            if cancel is not None:
                cancel.sleep(delay)
            else:
                self._sleep(delay)
        raise last or LLMError("Ollama call failed")
