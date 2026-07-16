"""Request-body ceilings (#4): a single oversized request must be rejected
before it is read fully into memory. Uses the offline stub app (no network; the
autouse egress guard is untouched)."""
from __future__ import annotations

import os

import pytest


@pytest.fixture(scope="module")
def client():
    # Force the offline single-user stub app BEFORE importing the server module
    # (which builds a Runner at import). Mirrors tests/test_markdown_output.py.
    os.environ["NOIR_BACKEND"] = "stub"
    os.environ["NOIR_AUTH_ENABLED"] = "0"
    from starlette.testclient import TestClient

    from noir_agentic_demo.api import server

    with TestClient(server.app) as c:
        yield c, server


def test_oversized_json_body_rejected_by_content_length(client):
    c, server = client
    # A body over the JSON ceiling is refused with 413 by the middleware, before
    # the route (or JSON parser) ever sees it.
    big = "x" * (server.MAX_JSON_BODY_BYTES + 1)
    resp = c.post(
        "/api/chat",
        content=f'{{"task": "{big}"}}',
        headers={"origin": "http://localhost:8000", "content-type": "application/json"},
    )
    assert resp.status_code == 413


def test_normal_json_body_passes_middleware(client):
    c, _ = client
    # A modest request is untouched by the limiter (sanity: no false positives).
    resp = c.post(
        "/api/chat",
        json={"task": "hello there", "mode": "chat"},
        headers={"origin": "http://localhost:8000"},
    )
    assert resp.status_code == 200


def test_import_rejects_oversized_turn(client):
    c, server = client
    huge = "y" * (server.MAX_IMPORT_TURN_CHARS + 1)
    resp = c.post(
        "/api/conversations/import",
        json={"title": "t", "turns": [{"role": "user", "content": huge}]},
        headers={"origin": "http://localhost:8000"},
    )
    assert resp.status_code == 413


def test_upload_rejects_oversized_file(client):
    c, server = client
    # First create a conversation to upload into.
    conv = c.post(
        "/api/conversations",
        json={"title": "up"},
        headers={"origin": "http://localhost:8000"},
    ).json()
    # A single file over the per-file cap is rejected. The multipart body is under
    # the multipart ceiling, so this exercises the per-file bounded read, not the
    # whole-body middleware.
    oversized = b"z" * (server.MAX_UPLOAD_BYTES + 1024)
    resp = c.post(
        f"/api/conversations/{conv['id']}/files",
        files={"files": ("big.txt", oversized, "text/plain")},
        headers={"origin": "http://localhost:8000"},
    )
    assert resp.status_code == 413
