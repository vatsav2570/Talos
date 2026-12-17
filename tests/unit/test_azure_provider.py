"""Azure provider behaviour against a fake OpenAI client (no network)."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import openai
import pytest

from desktop_agent.llm.azure_provider import AzureConfig, AzureOpenAIProvider, build_client
from desktop_agent.llm.base import (
    LLMAuthError,
    LLMBadResponse,
    LLMDeploymentNotFound,
    LLMMessage,
    LLMNotConfigured,
    LLMTransientError,
    LLMUnsupportedError,
    generate_structured,
)
from desktop_agent.llm.capabilities import detect_capabilities
from desktop_agent.llm.schemas import ACTION_ADAPTER
from desktop_agent.utils.logging import redact, register_secret

REQUEST = httpx.Request("POST", "https://x.openai.azure.com/openai/v1/responses")


def status_error(cls, code, message="boom", headers=None):
    return cls(message, response=httpx.Response(code, request=REQUEST, headers=headers or {}), body=None)


class FakeClient:
    """Script of results/exceptions per call; records requests."""

    def __init__(self, script, mode="responses"):
        self.script, self.calls = list(script), []
        outer = self

        def create(**kwargs):
            outer.calls.append(kwargs)
            item = outer.script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        self.responses = SimpleNamespace(create=create)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))


def resp(text):
    return SimpleNamespace(output_text=text, usage=None, output=[])


def chat(text):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text, refusal=None))], usage=None
    )


def provider(script, mode="responses", retries=3, **kw):
    sleeps = []
    cfg = AzureConfig(
        "https://x.openai.azure.com/", "k" * 32, "my-deployment", mode, max_retries=retries, **kw
    )
    p = AzureOpenAIProvider(cfg, client=FakeClient(script), sleep=sleeps.append)
    p.sleeps = sleeps
    return p


def test_responses_mode_request_shape_uses_deployment_name_and_images():
    p = provider([resp("OK")])
    p.complete(
        [LLMMessage("system", "sys"), LLMMessage("user", "look", images=["data:image/png;base64,AAA"])],
        json_mode=True,
    )
    call = p._client.calls[0]
    assert call["model"] == "my-deployment"
    assert call["text"] == {"format": {"type": "json_object"}}
    user = call["input"][1]["content"]
    assert user[0] == {"type": "input_text", "text": "look"}
    assert user[1] == {"type": "input_image", "image_url": "data:image/png;base64,AAA"}


def test_chat_mode_request_shape():
    p = provider([chat('{"a":1}')], mode="chat")
    out = p.complete([LLMMessage("user", "hi", images=["data:image/png;base64,AAA"])], json_mode=True)
    call = p._client.calls[0]
    assert out.text == '{"a":1}'
    assert call["model"] == "my-deployment" and call["response_format"] == {"type": "json_object"}
    assert call["messages"][0]["content"][1]["image_url"] == {"url": "data:image/png;base64,AAA"}


def test_auth_failure_is_never_retried():
    p = provider([status_error(openai.AuthenticationError, 401)] * 5)
    with pytest.raises(LLMAuthError):
        p.complete([LLMMessage("user", "x")])
    assert len(p._client.calls) == 1 and not p.sleeps


def test_deployment_not_found_not_retried():
    p = provider([status_error(openai.NotFoundError, 404)])
    with pytest.raises(LLMDeploymentNotFound):
        p.complete([LLMMessage("user", "x")])
    assert len(p._client.calls) == 1


def test_rate_limit_retries_with_exponential_backoff_then_succeeds():
    rl = status_error(openai.RateLimitError, 429)
    p = provider([rl, rl, resp("fine")])
    assert p.complete([LLMMessage("user", "x")]).text == "fine"
    assert len(p._client.calls) == 3
    assert len(p.sleeps) == 2 and p.sleeps[1] > p.sleeps[0] >= 1.0


def test_retry_after_header_is_honoured():
    rl = status_error(openai.RateLimitError, 429, headers={"retry-after": "7"})
    p = provider([rl, resp("ok")])
    p.complete([LLMMessage("user", "x")])
    assert p.sleeps[0] >= 7


def test_retries_are_bounded_and_timeouts_are_transient():
    timeouts = [openai.APITimeoutError(request=REQUEST)] * 10
    p = provider(timeouts, retries=2)
    with pytest.raises(LLMTransientError):
        p.complete([LLMMessage("user", "x")])
    assert len(p._client.calls) == 3  # 1 + 2 retries


def test_server_errors_retry_and_connection_errors_retry():
    p = provider(
        [status_error(openai.InternalServerError, 500), openai.APIConnectionError(request=REQUEST), resp("x")]
    )
    assert p.complete([LLMMessage("user", "x")]).text == "x"


def test_json_mode_rejection_falls_back_to_prompt_only():
    bad = status_error(openai.BadRequestError, 400, "Unsupported parameter: 'text.format'")
    p = provider([bad, resp('{"ok": true}')])
    out = p.complete([LLMMessage("user", "json please")], json_mode=True)
    assert out.text == '{"ok": true}'
    assert "text" not in p._client.calls[1]
    assert p._json_mode_ok is False


def test_image_rejection_surfaces_as_unsupported():
    bad = status_error(openai.BadRequestError, 400, "image_url content is not supported for this model")
    p = provider([bad])
    with pytest.raises(LLMUnsupportedError):
        p.complete([LLMMessage("user", "x", images=["data:image/png;base64,AA"])])


def test_empty_output_and_refusal_are_bad_responses():
    p = provider([resp("   ")], retries=0)
    with pytest.raises(LLMBadResponse):
        p.complete([LLMMessage("user", "x")])
    refusal = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=None, refusal="no"))], usage=None
    )
    p = provider([refusal], mode="chat", retries=0)
    with pytest.raises(LLMBadResponse):
        p.complete([LLMMessage("user", "x")])


def test_responses_output_items_fallback_parsing():
    item = SimpleNamespace(content=[SimpleNamespace(type="output_text", text="from items")])
    p = provider([SimpleNamespace(output_text="", usage=None, output=[item])])
    assert p.complete([LLMMessage("user", "x")]).text == "from items"


def test_structured_generation_repairs_malformed_output_then_validates():
    p = provider([resp("sorry, here you go: click the button"), resp('{"action":"wait","seconds":2}')])
    action, _ = generate_structured(p, [LLMMessage("user", "x")], ACTION_ADAPTER)
    assert action.action == "wait"
    assert "not valid" in p._client.calls[1]["input"][-1]["content"][0]["text"]


def test_structured_generation_gives_up_instead_of_executing_garbage():
    p = provider([resp("nope")] * 5)
    with pytest.raises(LLMBadResponse):
        generate_structured(p, [LLMMessage("user", "x")], ACTION_ADAPTER, repair_attempts=2)


def test_cancellation_is_checked_between_retries():
    from desktop_agent.execution.cancellation import CancellationToken, TaskCancelled

    token = CancellationToken()
    p = provider([status_error(openai.RateLimitError, 429)] * 3)
    token.cancel()
    with pytest.raises(TaskCancelled):
        p.complete([LLMMessage("user", "x")], cancel=token)
    assert not p._client.calls


def test_client_selection_v1_vs_versioned():
    v1 = build_client(AzureConfig("https://r.openai.azure.com", "key-12345678", "d"))
    assert type(v1).__name__ == "OpenAI" and str(v1.base_url) == "https://r.openai.azure.com/openai/v1/"
    versioned = build_client(
        AzureConfig("https://r.openai.azure.com", "key-12345678", "d", api_version="2025-03-01-preview")
    )
    assert type(versioned).__name__ == "AzureOpenAI"
    with pytest.raises(LLMNotConfigured):
        build_client(AzureConfig("", "", "d"))
    with pytest.raises(LLMNotConfigured):
        AzureOpenAIProvider(AzureConfig("https://r", "k" * 10, ""), client=object())


def test_secrets_never_appear_in_error_text():
    key = "0123456789abcdef0123456789abcdef"
    register_secret(key)
    err = status_error(openai.AuthenticationError, 401, f"Incorrect API key provided: {key}")
    p = provider([err])
    with pytest.raises(LLMAuthError) as exc:
        p.complete([LLMMessage("user", "x")])
    assert key not in str(exc.value)
    assert key not in redact(f"api_key={key} header Authorization: Bearer {key}")


def test_capability_detection_reports_real_results():
    class Fake(AzureOpenAIProvider):
        pass

    # text works, images rejected, json works
    script = [
        resp("OK"),
        status_error(openai.BadRequestError, 400, "images not supported"),
        resp('{"ok": true, "n": 3}'),
        status_error(openai.BadRequestError, 400, "tools not supported"),
    ]
    p = provider(script, retries=0)
    report = detect_capabilities(p, check_network=False)
    names = {c.name: c.ok for c in report.checks}
    assert report.usable
    assert names["Authentication"] and names["Text generation"]
    assert names["Image input (main deployment)"] is False
    assert names["Image input (vision deployment)"] is None  # no vision deployment configured
    assert (
        report.supports_structured_output and not report.supports_images and not report.supports_tool_calling
    )
    assert "text-only" in report.format()


def test_capability_detection_stops_on_auth_failure():
    p = provider([status_error(openai.AuthenticationError, 401)], retries=0)
    report = detect_capabilities(p, check_network=False)
    assert not report.usable
    assert [c.ok for c in report.checks if c.name == "Authentication"] == [False]
