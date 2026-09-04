"""The chat stream must reach the browser INCREMENTALLY, not in one lump at the
end. This is not cosmetic: the search-consent dialog exists only if a small
NDJSON line arrives while the episode is parked server-side waiting for the
answer. When an intermediary (or WebKit) holds the response, the dialog never
renders, the user has no control to click, and the turn looks like an
unexplained hang (docs/safari-consent-plan.md).

These tests pin the three cheap defenses: anti-buffering headers, first-line
padding, and an idle heartbeat.
"""
from __future__ import annotations

import json
import os
import time

import pytest

HDR = {"origin": "http://localhost:8000"}


@pytest.fixture(scope="module")
def api():
    # Same posture as tests/test_markdown_output.py: force the offline
    # single-user stub app before the server module is imported.
    os.environ["NOIR_BACKEND"] = "stub"
    os.environ["NOIR_AUTH_ENABLED"] = "0"
    from starlette.testclient import TestClient

    from noir_agentic_demo.api import server

    with TestClient(server.app) as client:
        yield client, server


def _chat(client, server, task="hello"):
    server.runner.client._script[:] = ["ANSWER: ok."]
    resp = client.post("/api/chat", json={"task": task, "mode": "chat"}, headers=HDR)
    assert resp.status_code == 200, resp.text
    return resp


def test_stream_carries_anti_buffering_headers(api):
    client, server = api
    resp = _chat(client, server)
    cache = resp.headers["cache-control"]
    # `no-transform` is the one that matters to a proxy: it forbids
    # recompressing (and therefore rebuffering) the body.
    assert "no-transform" in cache
    assert resp.headers["x-accel-buffering"] == "no"
    assert resp.headers["content-type"].startswith("application/x-ndjson")


def test_first_line_is_padded_start_event(api):
    client, server = api
    resp = _chat(client, server)
    lines = resp.text.splitlines()
    first = json.loads(lines[0])
    # Order and shape unchanged — the pad rides inside `start` so every line
    # stays valid NDJSON and clients that ignore unknown fields see no change.
    assert first["type"] == "start"
    assert first["conversation_id"]
    assert len(first["pad"]) >= 1024
    assert first["pad"].strip() == ""


def test_every_line_including_heartbeats_is_valid_json(api, monkeypatch):
    """A heartbeat must not break NDJSON parsing (a raw newline or whitespace
    line would make `JSON.parse` throw in the browser and kill the stream)."""
    client, server = api
    # Force heartbeats: shrink the idle gap AND make the episode slow enough to
    # have one. The stub answers in microseconds, so without the delay the queue
    # never goes idle and this test would silently assert nothing.
    monkeypatch.setattr(server, "STREAM_HEARTBEAT_S", 0.01)
    original = server.runner.run_episode

    def slow(*a, **kw):
        time.sleep(0.15)
        return original(*a, **kw)

    monkeypatch.setattr(server.runner, "run_episode", slow)
    resp = _chat(client, server, task="say something")
    events = [json.loads(line) for line in resp.text.splitlines()]
    assert "heartbeat" in [e["type"] for e in events]
    types = [e["type"] for e in events]
    assert types[0] == "start" and types[-1] == "final"
    assert "error" not in types
    # Heartbeats are contentless: they carry a type and nothing else.
    for ev in events:
        if ev["type"] == "heartbeat":
            assert set(ev) == {"type"}


def test_consent_wait_is_short_enough_to_read_as_declined(api):
    _client, server = api
    # 180s of dead air is indistinguishable from a broken app; the fallback
    # answer (no search) must arrive while the user is still watching.
    assert server.CONSENT_TIMEOUT_S <= 60
