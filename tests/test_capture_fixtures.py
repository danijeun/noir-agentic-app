"""The offline paths that exist for the documentation screenshots.

Both are capture-only, and both must be provably OFF by default: a fixture that
silently replaced a real search, or a script that silently replaced a real model
reply, would be a correctness hazard well beyond the docs."""
from __future__ import annotations

import json

import pytest

from noir_agentic_demo.model_client.scripted import ScriptedClient
from noir_agentic_demo.model_client.types import CompletionRequest, CompletionResponse, Message
from noir_agentic_demo.router_cfg.config import RouterConfig
from noir_agentic_demo.tools import brave


def _req(text: str, **kw) -> CompletionRequest:
    return CompletionRequest(messages=[Message(role="user", content=text)], **kw)


def test_scripted_client_matches_on_content_not_order():
    """The mode router's chit-chat check fires before the loop, so a positional
    script hands the loop the wrong reply. Matching on content is order-free."""
    client = ScriptedClient([
        ("tidal", CompletionResponse(content="search please", finish_reason="stop")),
    ])
    # An unrelated short classifier call must NOT consume the tidal entry.
    assert client.complete(_req("Is this small talk?", max_tokens=4)).content == "no"
    assert client.complete(_req("about TIDAL power")).content == "search please"


def test_scripted_client_falls_back_when_nothing_matches():
    client = ScriptedClient([])
    assert "unscripted" in client.complete(_req("anything")).content


def test_search_fixture_returns_canned_results_without_network(tmp_path, monkeypatch):
    fixture = tmp_path / "results.json"
    fixture.write_text(json.dumps([
        {"title": "T", "url": "https://example.org/x", "snippet": "S"},
    ]))
    monkeypatch.setenv("NOIR_SEARCH_FIXTURE", str(fixture))

    def explode(*a, **k):  # any HTTP attempt is a failure of the whole point
        raise AssertionError("fixture mode must not touch the network")

    monkeypatch.setattr(brave.httpx, "get", explode)
    results = brave.BraveSearch(api_key="unused").search("anything")
    assert [r.url for r in results] == ["https://example.org/x"]


def test_search_fixture_is_off_by_default(monkeypatch):
    monkeypatch.delenv("NOIR_SEARCH_FIXTURE", raising=False)
    assert brave._fixture_results() is None


def test_stub_script_is_off_by_default(monkeypatch):
    monkeypatch.delenv("NOIR_STUB_SCRIPT", raising=False)
    cfg = RouterConfig(backend="stub", stub_script="")
    assert type(cfg.make_client()).__name__ == "StubClient"


def test_missing_stub_script_raises_rather_than_silently_ignoring():
    cfg = RouterConfig(backend="stub", stub_script="/nonexistent/script.json")
    with pytest.raises(FileNotFoundError):
        cfg.make_client()
