"""Bridge-level proof that ChatRequest.file_ids drives document salience
(docs/document-context-plan.md P1): it used to resolve display chips only, so
an old upload and a just-attached one were indistinguishable to the loop."""
from __future__ import annotations

import json
import os

import pytest


@pytest.fixture(scope="module")
def api():
    os.environ["NOIR_BACKEND"] = "stub"
    os.environ["NOIR_AUTH_ENABLED"] = "0"
    from starlette.testclient import TestClient

    from noir_agentic_demo.api import server

    with TestClient(server.app) as client:
        yield client, server


HDR = {"origin": "http://localhost:8000"}


def _system_prompt_texts(server) -> list[str]:
    return [
        " ".join(m.content for m in req.messages)
        for req in server.runner.client.requests
    ]


def _setup_conversation_with_file(client):
    conv = client.post(
        "/api/conversations", json={"title": "t"}, headers=HDR
    ).json()
    conv_id = conv["id"]
    up = client.post(
        f"/api/conversations/{conv_id}/files",
        files={"files": ("resume.txt", b"Daniel Jeun. ML engineer. PyTorch, BM25.", "text/plain")},
        headers=HDR,
    ).json()
    file_id = up["files"][0]["id"]
    return conv_id, file_id


def _chat(client, server, conv_id, task, file_ids):
    server.runner.client.requests.clear()
    server.runner.client._script[:] = ["ANSWER: ok."]
    resp = client.post(
        "/api/chat",
        json={"task": task, "conversation_id": conv_id, "mode": "chat",
              "file_ids": file_ids},
        headers=HDR,
    )
    assert resp.status_code == 200, resp.text
    [json.loads(l) for l in resp.text.splitlines()]
    return " ".join(_system_prompt_texts(server))


def test_file_ids_drive_salience_at_the_bridge(api):
    client, server = api
    conv_id, file_id = _setup_conversation_with_file(client)

    # Unrelated question, nothing attached to THIS turn -> background.
    prompt = _chat(client, server, conv_id, "what is the capital of France?", [])
    assert "authoritative source material" not in prompt
    assert "ATTACHED DOCUMENTS" not in prompt  # no excerpt frame at all
    assert "PyTorch" not in prompt  # the file's content never reached the model
    assert "ATTACHED FILES" in prompt  # but the manifest did: never deny a file

    # Same unrelated question, but the user attached the file to THIS turn ->
    # foreground: they meant it, so the full document treatment applies.
    prompt = _chat(client, server, conv_id, "what is the capital of France?", [file_id])
    assert "authoritative source material" in prompt
    assert "PyTorch" in prompt
