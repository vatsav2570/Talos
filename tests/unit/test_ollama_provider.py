"""Ollama provider and model listing behaviour against httpx.MockTransport (no network)."""

from __future__ import annotations

import json

import httpx
import pytest

from desktop_agent.llm.base import (
    LLMBadResponse,
    LLMDeploymentNotFound,
    LLMMessage,
    LLMNotConfigured,
    LLMTimeoutError,
    LLMTransientError,
    LLMUnsupportedError,
)
from desktop_agent.llm.ollama_provider import (
    OllamaConfig,
    OllamaProvider,
    list_ollama_models,
    normalize_ollama_url,
)


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_normalize_ollama_url():
    assert normalize_ollama_url("http://localhost:11434/") == "http://localhost:11434"
    assert normalize_ollama_url("localhost:11434") == "http://localhost:11434"
    assert normalize_ollama_url("https://ollama.internal/api") == "https://ollama.internal/api"
    with pytest.raises(LLMNotConfigured):
        normalize_ollama_url("")
    with pytest.raises(LLMNotConfigured):
        normalize_ollama_url("ftp://localhost:11434")


def test_list_ollama_models_parses_and_deduplicates():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert str(request.url) == "http://localhost:11434/api/tags"
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "llama3.2:latest"},
                    {"name": "qwen2.5-vl:7b"},
                    {"name": "llama3.2:latest"},
                    {"model": "mistral:7b"},
                ]
            },
        )

    models = list_ollama_models("localhost:11434/", client=_mock_client(handler))
    assert models == ["llama3.2:latest", "qwen2.5-vl:7b", "mistral:7b"]


def test_list_ollama_models_errors():
    def conn_error(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(LLMTransientError):
        list_ollama_models("http://localhost:11434", client=_mock_client(conn_error))

    def timeout_error(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(LLMTimeoutError):
        list_ollama_models("http://localhost:11434", client=_mock_client(timeout_error))

    with pytest.raises(LLMBadResponse):
        list_ollama_models(
            "http://localhost:11434",
            client=_mock_client(lambda _r: httpx.Response(200, json={"unexpected": []})),
        )


def test_ollama_provider_chat_payload_images_and_json_mode():
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://localhost:11434/api/chat"
        body = json.loads(request.content.decode("utf-8"))
        captured.append(body)
        return httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": '{"ok": true}'},
                "prompt_eval_count": 10,
                "eval_count": 4,
            },
        )

    p = OllamaProvider(
        OllamaConfig(base_url="http://localhost:11434", model="qwen2.5-vl:7b"),
        client=_mock_client(handler),
    )
    resp = p.complete(
        [
            LLMMessage("system", "sys"),
            LLMMessage("user", "see", images=["data:image/png;base64,QUFB"]),
        ],
        json_mode=True,
    )
    assert resp.text == '{"ok": true}'
    assert resp.usage["eval_count"] == 4
    req = captured[0]
    assert req["model"] == "qwen2.5-vl:7b"
    assert req["stream"] is False
    assert req["format"] == "json"
    assert req["messages"][1]["images"] == ["QUFB"]


def test_ollama_provider_retries_transient_and_maps_404_and_vision_errors():
    calls = 0

    def transient_then_ok(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, json={"error": "busy"})
        return httpx.Response(200, json={"message": {"content": "OK"}})

    sleeps: list[float] = []
    p = OllamaProvider(
        OllamaConfig(base_url="http://localhost:11434", model="llama3.2", max_retries=2),
        client=_mock_client(transient_then_ok),
        sleep=sleeps.append,
    )
    assert p.complete([LLMMessage("user", "hi")]).text == "OK"
    assert len(sleeps) == 1

    p404 = OllamaProvider(
        OllamaConfig(base_url="http://localhost:11434", model="missing", max_retries=0),
        client=_mock_client(lambda _r: httpx.Response(404, json={"error": "model 'missing' not found"})),
    )
    with pytest.raises(LLMDeploymentNotFound):
        p404.complete([LLMMessage("user", "hi")])

    p_no_vision = OllamaProvider(
        OllamaConfig(base_url="http://localhost:11434", model="text-only", max_retries=0),
        client=_mock_client(lambda _r: httpx.Response(400, json={"error": "does not support multimodal"})),
    )
    with pytest.raises(LLMUnsupportedError) as exc_info:
        p_no_vision.complete([LLMMessage("user", "see", images=["data:image/png;base64,AAA"])])
    assert "image" in str(exc_info.value).lower()


def test_ollama_provider_requires_url_and_model():
    with pytest.raises(LLMNotConfigured):
        OllamaProvider(OllamaConfig(base_url="", model="llama3.2"))
    with pytest.raises(LLMNotConfigured):
        OllamaProvider(OllamaConfig(base_url="http://localhost:11434", model=""))


def test_ollama_capabilities_and_connection_dispatch(monkeypatch):
    from desktop_agent.application import test_llm_connection
    from desktop_agent.config import Settings
    from desktop_agent.llm.capabilities import detect_capabilities

    responses = [
        httpx.Response(200, json={"message": {"content": "OK"}}),
        httpx.Response(400, json={"error": "model does not support vision"}),
        httpx.Response(200, json={"message": {"content": '{"ok": true, "n": 3}'}}),
    ]

    def handler(_request: httpx.Request) -> httpx.Response:
        return responses.pop(0)

    cfg = OllamaConfig(base_url="http://localhost:11434", model="llama3.2", max_retries=0)
    p = OllamaProvider(cfg, client=_mock_client(handler))
    report = detect_capabilities(p, cfg, check_network=False)
    assert report.usable
    assert report.supports_structured_output
    assert not report.supports_images
    assert "Ollama" in report.format()

    s = Settings(_env_file=None, llm_mode="offline", ollama_base_url="", ollama_model="")
    assert "Ollama is not configured" in test_llm_connection(s)
    s.ollama_base_url = "http://localhost:11434"
    assert "select a model" in test_llm_connection(s)
