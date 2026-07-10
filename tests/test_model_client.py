from __future__ import annotations

import httpx
import pytest
import respx

from noir_agentic_demo.model_client.client import RouterClient
from noir_agentic_demo.model_client.stub import StubClient
from noir_agentic_demo.model_client.types import (
    CompletionRequest,
    Message,
    SamplingPreset,
)
from noir_agentic_demo.router_cfg.config import MODEL_ID, RouterConfig

BASE = "https://api.oppyai.com/v1"


def _cfg() -> RouterConfig:
    return RouterConfig(base_url=BASE, api_key="sk_test_demo", backend="router")


def _req(**kw) -> CompletionRequest:
    return CompletionRequest(messages=[Message(role="user", content="hi")], **kw)


def _ok_payload(content="hello", finish="stop") -> dict:
    return {
        "id": "x", "object": "chat.completion", "created": 0, "model": MODEL_ID,
        "choices": [{"index": 0, "finish_reason": finish,
                     "message": {"role": "assistant", "content": content}}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
    }


@respx.mock
def test_auth_header_and_model():
    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, json=_ok_payload())
    )
    resp = RouterClient(_cfg()).complete(_req())
    sent = route.calls.last.request
    assert sent.headers["NOIR-API-KEY"] == "sk_test_demo"
    assert f'"model":"{MODEL_ID}"'.encode() in sent.content.replace(b" ", b"")
    assert resp.content == "hello"
    assert resp.usage.total_tokens == 8


@respx.mock
def test_thinking_toggle_sent_only_when_disabled():
    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, json=_ok_payload())
    )
    client = RouterClient(_cfg())
    client.complete(_req(enable_thinking=False))
    assert b"enable_thinking" in route.calls.last.request.content
    client.complete(_req(enable_thinking=True))
    assert b"enable_thinking" not in route.calls.last.request.content


@respx.mock
def test_low_effort_maps_to_chat_template_kwargs():
    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, json=_ok_payload())
    )
    client = RouterClient(_cfg())
    # thinking ON + low_effort → both flags sent so the router shortens reasoning
    client.complete(_req(enable_thinking=True, low_effort=True))
    body = route.calls.last.request.content
    assert b'"enable_thinking": true' in body or b'"enable_thinking":true' in body
    assert b"low_effort" in body
    # low_effort is meaningless without thinking — never sent when thinking is OFF
    client.complete(_req(enable_thinking=False, low_effort=True))
    assert b"low_effort" not in route.calls.last.request.content


@respx.mock
def test_native_tools_passthrough_and_tool_calls_parsed():
    payload = {
        "id": "x", "object": "chat.completion", "created": 0, "model": MODEL_ID,
        "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
            "role": "assistant", "content": None,
            "tool_calls": [{"id": "call_9", "type": "function", "function": {
                "name": "web_search", "arguments": '{"query": "nvda price"}'}}]}}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
    }
    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, json=payload)
    )
    tools = [{"type": "function", "function": {"name": "web_search",
              "parameters": {"type": "object", "properties": {}}}}]
    resp = RouterClient(_cfg()).complete(_req(tools=tools))
    assert b'"tools"' in route.calls.last.request.content  # schema sent to router
    assert resp.finish_reason == "tool_calls"
    assert resp.tool_calls and resp.tool_calls[0].function.name == "web_search"
    assert resp.tool_calls[0].id == "call_9"


def test_temperature_zero_rejected():
    client = RouterClient(_cfg())
    with pytest.raises(ValueError):
        client.complete(_req(sampling=SamplingPreset(temperature=0)))


@respx.mock
def test_retry_on_429_then_success(monkeypatch):
    monkeypatch.setattr("noir_agentic_demo.model_client.retry.time.sleep", lambda s: None)
    route = respx.post(f"{BASE}/chat/completions").mock(
        side_effect=[
            httpx.Response(429, json={"error": {"message": "slow down", "type": "rate"}}),
            httpx.Response(200, json=_ok_payload()),
        ]
    )
    resp = RouterClient(_cfg()).complete(_req())
    assert resp.content == "hello"
    assert route.call_count == 2


@respx.mock
def test_no_retry_on_401():
    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(401, json={"error": {"message": "bad key", "type": "auth"}})
    )
    with pytest.raises(Exception):
        RouterClient(_cfg()).complete(_req())
    assert route.call_count == 1


@respx.mock
def test_finish_reason_length():
    respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, json=_ok_payload(finish="length"))
    )
    assert RouterClient(_cfg()).complete(_req()).finish_reason == "length"


def test_stub_script_and_capture():
    stub = StubClient(script=["first", "{not json"])
    r1 = stub.complete(_req())
    r2 = stub.complete(_req())
    assert r1.content == "first"
    assert r2.content == "{not json"
    assert len(stub.requests) == 2


def test_stub_stream():
    stub = StubClient(script=["abcdefghij"])
    assert "".join(stub.complete_stream(_req())) == "abcdefghij"


def test_config_factory():
    assert isinstance(RouterConfig(backend="stub").make_client(), StubClient)


def _sse(*contents: str) -> bytes:
    import json

    lines = []
    for c in contents:
        lines.append("data: " + json.dumps(
            {"choices": [{"index": 0, "delta": {"content": c}, "finish_reason": None}]}
        ))
    lines.append("data: " + json.dumps(
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
    ))
    lines.append("data: [DONE]")
    return ("\n\n".join(lines) + "\n\n").encode()


@respx.mock
def test_stream_retries_transport_drop_before_first_token(monkeypatch):
    # Don't actually sleep through the backoff during the test.
    monkeypatch.setattr("noir_agentic_demo.model_client.client.time.sleep", lambda *_: None)
    calls = {"n": 0}

    def responder(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.RemoteProtocolError(
                "peer closed connection without sending complete message body "
                "(incomplete chunked read)"
            )
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=_sse("hel", "lo")
        )

    respx.post(f"{BASE}/chat/completions").mock(side_effect=responder)
    tokens: list[str] = []
    resp = RouterClient(_cfg()).complete_streaming(_req(), tokens.append)
    assert calls["n"] == 2  # first attempt dropped, retried clean
    assert "".join(tokens) == "hello"
    assert resp.content == "hello"


@respx.mock
def test_stream_does_not_retry_4xx(monkeypatch):
    monkeypatch.setattr("noir_agentic_demo.model_client.client.time.sleep", lambda *_: None)
    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(400, json={"error": {"message": "bad", "type": "x"}})
    )
    with pytest.raises(Exception):
        RouterClient(_cfg()).complete_streaming(_req(), lambda _t: None)
    assert route.call_count == 1  # 400 is never retried
