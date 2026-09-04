"""Search consent must not depend on ONE stream event surviving the network.

Background (docs/safari-consent-plan.md §0-REV): a consent prompt was delivered
as a single ~200-byte NDJSON line on an open response while the episode parked
server-side for the answer. There was no second delivery path, no retry, and no
signal back that a human had ever seen it — so an event lost in transit, or a
decision routed to a different backend, produced three minutes of dead air and
an answer written without a search. Nothing in the UI could report which.

Tier 2 pins three properties:
  1. a pending prompt is READABLE (GET /api/chat/pending), not only pushed;
  2. the episode gives up FAST unless the browser acknowledges the prompt;
  3. a decision that lands on the wrong instance says so, instead of 404ing.
"""
from __future__ import annotations

import os
import threading
import time

import pytest

from noir_agentic_demo.loop.types import ConsentRequest

HDR = {"origin": "http://localhost:8000"}


@pytest.fixture(scope="module")
def api():
    os.environ["NOIR_BACKEND"] = "stub"
    os.environ["NOIR_AUTH_ENABLED"] = "0"
    from starlette.testclient import TestClient

    from noir_agentic_demo.api import server

    with TestClient(server.app) as client:
        yield client, server


def _park(server, client, *, ack: bool, answer: dict | None = None) -> dict:
    """Drive the server's real on_consent callback on a background thread, the
    way a live episode does, and report what it decided."""
    out: dict = {}

    events: list = []

    def episode() -> None:
        out["decision"] = server.await_consent(
            ConsentRequest(
                query="weather in newark",
                reason="current data",
                user_input="weather?",
            ),
            sub="local",
            emit=events.append,
        )
        out["events"] = events

    t = threading.Thread(target=episode, daemon=True)
    t.start()

    # Wait for the prompt to become visible via the poll route.
    deadline = time.time() + 5
    pending = None
    while time.time() < deadline:
        body = client.get("/api/chat/pending").json()
        if body["pending"]:
            pending = body["pending"]
            break
        time.sleep(0.02)
    assert pending, "prompt never became readable via /api/chat/pending"
    out["pending"] = pending
    out["instance"] = client.get("/api/chat/pending").json()["instance"]

    if ack:
        client.post(
            "/api/chat/consent/ack",
            json={"pending_id": pending["pending_id"]},
            headers=HDR,
        )
    if answer is not None:
        client.post(
            "/api/chat/consent",
            json={"pending_id": pending["pending_id"], **answer},
            headers=HDR,
        )
    t.join(timeout=10)
    assert not t.is_alive(), "episode thread never resumed"
    return out


def test_pending_prompt_is_readable_not_only_pushed(api):
    """The poll fallback: a client that never saw the stream event can still
    discover the prompt and answer it."""
    client, server = api
    out = _park(server, client, ack=True, answer={"approved": True, "query": "ok"})
    assert out["pending"]["query"] == "weather in newark"
    assert out["pending"]["disclosure"]  # the same disclosure the modal shows
    assert out["decision"].approved is True
    assert out["decision"].query == "ok"


def test_unacknowledged_prompt_is_abandoned_quickly(api, monkeypatch):
    """No ack means no human is looking at a dialog. The episode must fall back
    in seconds — the whole bug was burning the full window on dead air."""
    client, server = api
    monkeypatch.setattr(server, "CONSENT_ACK_TIMEOUT_S", 0.3)
    started = time.time()
    out = _park(server, client, ack=False)
    elapsed = time.time() - started
    assert out["decision"].approved is False
    assert elapsed < 3, f"took {elapsed:.1f}s to give up on an undelivered prompt"
    # The audit reason must distinguish this from a user pressing Cancel.
    assert "never acknowledged" in (out["decision"].reason or "")


def test_acknowledged_but_unanswered_has_its_own_reason(api, monkeypatch):
    client, server = api
    monkeypatch.setattr(server, "CONSENT_TIMEOUT_S", 0.3)
    out = _park(server, client, ack=True)
    assert out["decision"].approved is False
    assert "expired without an answer" in (out["decision"].reason or "")


def test_decision_to_a_foreign_instance_names_the_routing_problem(api):
    """Pending state is per-process. A decision that reaches another instance
    can never work, and must not masquerade as an expired prompt."""
    client, _server = api
    res = client.post(
        "/api/chat/consent",
        json={
            "pending_id": "does-not-exist",
            "approved": True,
            "query": "x",
            "instance": "some-other-box",
        },
        headers=HDR,
    )
    assert res.status_code == 409
    assert "different server instance" in res.json()["detail"]

    # Same id without the instance hint stays a plain 404.
    res = client.post(
        "/api/chat/consent",
        json={"pending_id": "does-not-exist", "approved": True, "query": "x"},
        headers=HDR,
    )
    assert res.status_code == 404


def test_ack_for_an_unknown_prompt_is_a_noop(api):
    """An ack is a hint, never an authorization — unknown ids must not error."""
    client, _server = api
    res = client.post(
        "/api/chat/consent/ack", json={"pending_id": "nope"}, headers=HDR
    )
    assert res.status_code == 200
