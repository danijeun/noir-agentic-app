"""Deep Markdown-output fidelity suite (docs/markdown-test-plan.md).

Contract under test: the Markdown the model generates as its answer reaches the
user BYTE-FOR-BYTE, on every answer path (parse, stream, synthesis, bridge).
The parser may strip protocol scaffolding (think-blocks, the ANSWER: marker and
its decoration) but must never eat or reorder characters of the answer body —
a single lost `**` or `_` breaks the rendered output.
"""
from __future__ import annotations

import json
import os
from typing import Callable

import pytest

from noir_agentic_demo.loop.controller import LoopConfig, LoopController
from noir_agentic_demo.loop.parser import parse_action
from noir_agentic_demo.model_client.stub import StubClient
from noir_agentic_demo.model_client.types import CompletionRequest, CompletionResponse

TOOL_BLOCK = (
    '```json\n{"tool": "web_search", "query": "nvda price", '
    '"reason": "current data"}\n```'
)

# Markdown-rich answer bodies the prompts explicitly ask the model to produce
# (tables, fenced code, nested lists, LaTeX math, blockquotes, GFM extras).
MD_BODIES = {
    "table": (
        "The comparison:\n\n"
        "| Model | Params | Context |\n"
        "|-------|-------:|---------|\n"
        "| nano  | 9B     | 64K     |\n"
        "| Super | 120B   | 1M      |\n\n"
        "Super wins (per nvidia.com)."
    ),
    "fenced_code": (
        "Use a generator:\n\n"
        "```python\ndef fib():\n    a, b = 0, 1\n    while True:\n"
        "        yield a\n        a, b = b, a + b\n```\n\nCall `next()` on it."
    ),
    "json_code_sample": (
        "A request body looks like this:\n\n"
        '```json\n{"tool": "web_search", "query": "example", "kind": "web"}\n```\n\n'
        "The `query` field is required."
    ),
    "math": (
        "Euler's identity is $e^{i\\pi} + 1 = 0$. For the integral:\n\n"
        "$$\\int_0^1 x^2\\,dx = \\frac{1}{3}$$\n\n"
        "Both follow from calculus."
    ),
    "nested_lists": (
        "Steps:\n\n1. Install it\n2. Configure:\n   - set the key\n"
        "   - set the host\n3. Run it\n\nDone."
    ),
    "blockquote_inline": (
        "> Simplicity is prerequisite for reliability.\n\n"
        "So prefer **bold moves** with `small diffs` — *always*."
    ),
    "gfm_extras": (
        "Progress:\n\n- [x] parser\n- [ ] renderer\n\n"
        "~~Old plan~~ superseded. See [docs](https://example.com/docs)."
    ),
}

MARKERS = ["ANSWER:", "ANSWER :", "**ANSWER:**", "__ANSWER:__", "### ANSWER:", "> ANSWER:"]


# ---------------------------------------------------------------------------
# 1. Parser fidelity: the answer body survives byte-for-byte
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(MD_BODIES))
@pytest.mark.parametrize("marker", MARKERS)
def test_markdown_body_survives_parse_byte_for_byte(name: str, marker: str):
    body = MD_BODIES[name]
    action = parse_action(f"{marker} {body}")
    assert action.kind == "answer", (marker, name)
    assert action.answer == body, (marker, name)


@pytest.mark.parametrize("name", sorted(MD_BODIES))
def test_markdown_body_survives_marker_on_own_line(name: str):
    body = MD_BODIES[name]
    action = parse_action(f"**ANSWER:**\n\n{body}")
    assert action.kind == "answer"
    assert action.answer == body


def test_json_code_sample_in_answer_is_not_a_tool_call():
    # An answer that CONTAINS a ```json block (e.g. documentation) must stay an
    # answer — the marker check runs before the tool-block extraction.
    action = parse_action(f"ANSWER: {MD_BODIES['json_code_sample']}")
    assert action.kind == "answer"
    assert action.tool_call is None


def test_answer_with_think_block_and_markdown_intact():
    body = MD_BODIES["table"]
    action = parse_action(f"<think>compare them</think>ANSWER: {body}")
    assert action.answer == body


# ---------------------------------------------------------------------------
# 2. Parser edge cases: marker decoration must not eat the answer's own
#    Markdown (leading emphasis is CONTENT, not decoration)
# ---------------------------------------------------------------------------

def test_answer_starting_with_bold_keeps_opening_stars():
    action = parse_action("ANSWER: **Paris** is the capital of France.")
    assert action.answer == "**Paris** is the capital of France."


def test_answer_starting_with_italic_keeps_opening_underscore():
    action = parse_action("ANSWER: _Paris_ is the capital.")
    assert action.answer == "_Paris_ is the capital."


def test_answer_starting_with_single_star_italic():
    action = parse_action("ANSWER: *Paris* is the capital.")
    assert action.answer == "*Paris* is the capital."


def test_bold_marker_with_colon_outside_emphasis_parses():
    # The model also emits `**ANSWER**:` (colon outside the bold). Rejecting it
    # costs a full reparse round-trip.
    action = parse_action("**ANSWER**: Paris is the capital.")
    assert action.kind == "answer"
    assert action.answer == "Paris is the capital."


def test_decorated_marker_followed_by_bold_content():
    action = parse_action("**ANSWER:** **Bold** lead, then detail.")
    assert action.answer == "**Bold** lead, then detail."


def test_answer_marker_inside_code_block_is_not_a_marker():
    # An answer EXPLAINING the protocol quotes the marker inside a fenced code
    # block. That occurrence must not trigger the multi-marker degenerate-case
    # handling (which truncates to one paragraph of the wrong text).
    body = (
        "End your reply like this:\n\n"
        "```\nANSWER: <your final text>\n```\n\n"
        "Everything after the marker is shown to the user."
    )
    action = parse_action(f"ANSWER: {body}")
    assert action.kind == "answer"
    assert action.answer == body


def test_leaked_reasoning_multi_marker_still_recovers_last_answer():
    # Regression guard for the existing degenerate-case behavior: when the
    # router drops </think> and untagged reasoning containing its own ANSWER:
    # drafts leaks through, the LAST marker's paragraph wins.
    text = (
        "ANSWER: maybe Paris? No, reason it out first.\n"
        "The user asked for the capital, so be direct.\n"
        "ANSWER: Paris is the capital of France.\n\n"
        "Wait, that is already sent."
    )
    action = parse_action(text)
    assert action.answer == "Paris is the capital of France."


# ---------------------------------------------------------------------------
# 3. Streaming fidelity: concat(on_token deltas) == final answer, for ANY
#    chunking of the model stream
# ---------------------------------------------------------------------------

class ChunkyStub(StubClient):
    """StubClient whose streaming replay uses a configurable chunk size, so we
    can prove the answer-sink invariant holds for any chunk boundary — down to
    one character at a time (marker split across deltas)."""

    def __init__(self, script, chunk: int) -> None:
        super().__init__(script=script)
        self._chunk = chunk

    def complete_streaming(
        self,
        req: CompletionRequest,
        on_token: Callable[[str], None],
        on_reasoning: "Callable[[str], None] | None" = None,
        *,
        forward_content: bool = True,
    ) -> CompletionResponse:
        resp = self._next(req)
        if on_reasoning is not None and resp.reasoning:
            on_reasoning(resp.reasoning)
        if forward_content:
            for i in range(0, len(resp.content), self._chunk):
                on_token(resp.content[i : i + self._chunk])
        return resp


CHUNK_SIZES = [1, 2, 3, 5, 8, 13]


@pytest.mark.parametrize("chunk", CHUNK_SIZES)
@pytest.mark.parametrize("name", sorted(MD_BODIES))
def test_stream_concat_equals_final_answer(name: str, chunk: int):
    body = MD_BODIES[name]
    stub = ChunkyStub(script=[f"ANSWER: {body}"], chunk=chunk)
    tokens: list[str] = []
    result = LoopController(stub).run("Explain it", mode="chat", on_token=tokens.append)
    assert result.answer == body
    assert "".join(tokens) == result.answer, (name, chunk)


@pytest.mark.parametrize("chunk", CHUNK_SIZES)
@pytest.mark.parametrize(
    "reply",
    [
        "**ANSWER:** **Bold** lead with `code` and $x^2$ math.",
        "**ANSWER:**\n\n| a | b |\n|---|---|\n| 1 | 2 |",
        "<think>short deliberation</think>ANSWER: _Emphasis_ opens this answer.",
        "### ANSWER:\nA heading-decorated marker, *italic* body.",
        "ANSWER: *Italic* start survives any chunk boundary.",
    ],
)
def test_stream_decorated_markers_no_garbage_any_chunking(reply: str, chunk: int):
    # The sink re-derives the visible answer on every delta; a decorated marker
    # split across deltas must never emit stray marker characters or drop the
    # answer's opening emphasis.
    stub = ChunkyStub(script=[reply], chunk=chunk)
    tokens: list[str] = []
    result = LoopController(stub).run("Explain it", mode="chat", on_token=tokens.append)
    assert "".join(tokens) == result.answer, (reply, chunk)
    assert "ANSWER" not in "".join(tokens)


@pytest.mark.parametrize("chunk", [1, 7])
def test_stream_tool_step_then_markdown_answer(chunk: int):
    body = MD_BODIES["table"]
    stub = ChunkyStub(script=[TOOL_BLOCK, f"ANSWER: {body}"], chunk=chunk)
    tokens: list[str] = []
    result = LoopController(
        stub, tools={"web_search": lambda tc, task: "[QUARANTINED] facts [END]"}
    ).run("Compare the models", mode="auto", on_token=tokens.append)
    assert result.answer == body
    # The tool-step JSON must stream NOTHING; only the answer reaches the sink.
    assert "".join(tokens) == body


@pytest.mark.parametrize("chunk", [1, 7])
def test_stream_synthesis_after_search_markdown_intact(chunk: int):
    # Production path (Runner): stream_answer_after_search=True → the answer is
    # produced by the tool-less streaming synthesis. Whole output is the answer.
    body = MD_BODIES["math"]
    stub = ChunkyStub(script=[TOOL_BLOCK, body], chunk=chunk)
    tokens: list[str] = []
    result = LoopController(
        stub,
        tools={"web_search": lambda tc, task: "[QUARANTINED] facts [END]"},
        config=LoopConfig(stream_answer_after_search=True),
    ).run("Integrate x squared", mode="auto", on_token=tokens.append)
    assert result.answer == body
    assert "".join(tokens) == body


@pytest.mark.parametrize("chunk", [1, 8])
def test_stream_converse_markdown_passthrough(chunk: int):
    reply = "You're welcome! Ping me *any time*."
    stub = ChunkyStub(script=[reply], chunk=chunk)
    tokens: list[str] = []
    result = LoopController(stub).run("thanks!", mode="converse", on_token=tokens.append)
    assert result.answer == reply
    assert "".join(tokens) == reply


# ---------------------------------------------------------------------------
# 4. Bridge: /api/chat NDJSON — token events concatenate to final.answer and
#    the persisted turn matches
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def api():
    # Force the offline single-user stub app regardless of .env (which may set
    # backend=router and auth=on for live runs). Env vars win over env_file for
    # pydantic-settings, and load_dotenv never overrides existing vars — but
    # only if we set these BEFORE the server module (→ Runner) is imported.
    os.environ["NOIR_BACKEND"] = "stub"
    os.environ["NOIR_AUTH_ENABLED"] = "0"
    from starlette.testclient import TestClient

    from noir_agentic_demo.api import server

    with TestClient(server.app) as client:
        yield client, server


def _post_chat(client, task: str, mode: str = "chat"):
    resp = client.post(
        "/api/chat",
        json={"task": task, "mode": mode},
        headers={"origin": "http://localhost:8000"},
    )
    assert resp.status_code == 200
    events = [json.loads(line) for line in resp.text.splitlines()]
    return events


@pytest.mark.parametrize("name", ["table", "fenced_code", "math"])
def test_bridge_ndjson_stream_matches_final_answer(api, name: str):
    client, server = api
    body = MD_BODIES[name]
    server.runner.client._script[:] = [f"ANSWER: {body}"]

    events = _post_chat(client, "Explain it in markdown")
    types = [e["type"] for e in events]
    assert types[0] == "start" and types[-1] == "final"
    assert "error" not in types

    final = events[-1]
    assert final["answer"] == body
    streamed = "".join(e["text"] for e in events if e["type"] == "token")
    assert streamed == final["answer"]

    # The persisted assistant turn is the same authoritative answer.
    conv_id = final["conversation_id"]
    conv = client.get(f"/api/conversations/{conv_id}").json()
    turns = conv["turns"] if isinstance(conv, dict) and "turns" in conv else conv
    assistant = [t for t in turns if t["role"] == "assistant"]
    assert assistant and assistant[-1]["content"] == body

    client.delete(
        f"/api/conversations/{conv_id}",
        headers={"origin": "http://localhost:8000"},
    )


def test_bridge_ndjson_lines_are_valid_json(api):
    client, server = api
    server.runner.client._script[:] = [
        "ANSWER: A newline-heavy answer:\n\n- item one\n- item two\n\nend."
    ]
    resp = client.post(
        "/api/chat",
        json={"task": "list please", "mode": "chat"},
        headers={"origin": "http://localhost:8000"},
    )
    # Every NDJSON line parses on its own — embedded newlines in the answer must
    # be escaped inside one JSON object, never split across lines.
    events = [json.loads(line) for line in resp.text.splitlines()]
    final = [e for e in events if e["type"] == "final"]
    assert len(final) == 1
    assert "\n\n- item one\n- item two" in final[0]["answer"]
    client.delete(
        f"/api/conversations/{final[0]['conversation_id']}",
        headers={"origin": "http://localhost:8000"},
    )


# --- leaked ANSWER: prefix on the non-ReAct paths -------------------------
# The synthesis and converse steps stream their WHOLE output as the answer, so
# the sink's marker strip used to be skipped for them (`react=False`). But the
# model copies the marker out of context anyway: a post-search synthesis call
# inherits the ReAct system prompt + tool observations, which spell `ANSWER:`
# out seven times, and one "No ANSWER: prefix" clause does not reliably win.
# The marker then reached the user in the live stream AND in the persisted
# answer. These pin all three paths (react=True included, for contrast).

_LEAKED = ["ANSWER: ", "**ANSWER:** ", "### ANSWER:\n", "  ANSWER : "]


@pytest.mark.parametrize("marker", _LEAKED)
def test_synthesis_never_leaks_answer_marker(marker: str):
    body = "NVDA closed at **$142.31** (reuters.com)."
    stub = StubClient(script=[TOOL_BLOCK, f"{marker}{body}"])
    tokens: list[str] = []
    result = LoopController(
        stub,
        tools={"web_search": lambda tc, task: "[QUARANTINED] facts [END]"},
        config=LoopConfig(stream_answer_after_search=True, native_tools=False),
    ).run("what did nvda close at", mode="search", on_token=tokens.append)
    assert result.answer == body
    assert "ANSWER" not in "".join(tokens)


@pytest.mark.parametrize("marker", _LEAKED)
def test_converse_never_leaks_answer_marker(marker: str):
    body = "Thanks, glad it helped!"
    stub = StubClient(script=[f"{marker}{body}"])
    tokens: list[str] = []
    result = LoopController(stub, config=LoopConfig(native_tools=False)).run(
        "thanks!", mode="converse", on_token=tokens.append
    )
    assert result.answer == body
    assert "ANSWER" not in "".join(tokens)


@pytest.mark.parametrize("chunk", CHUNK_SIZES)
def test_converse_stream_survives_marker_split_across_deltas(chunk: int):
    # The reason `answer_prefix_pending` exists: mid-stream, the partial delta
    # "ANS" carries no marker and would be emitted as content, and then the
    # completed "ANSWER: hi" strips to something SHORTER than what was already
    # emitted — which the sink's monotonic length check turns into a silently
    # truncated answer. Emission must hold back until the question is settled.
    body = "Glad to hear it, and happy to keep going."
    stub = ChunkyStub(script=[f"ANSWER: {body}"], chunk=chunk)
    tokens: list[str] = []
    result = LoopController(stub, config=LoopConfig(native_tools=False)).run(
        "thanks!", mode="converse", on_token=tokens.append
    )
    assert result.answer == body
    assert "".join(tokens) == body, chunk


@pytest.mark.parametrize("chunk", CHUNK_SIZES)
def test_converse_answer_starting_like_the_marker_is_not_eaten(chunk: int):
    # The hold-back must release intact for an answer whose opening characters
    # merely LOOK like a marker forming ("A", "AN", "ANSW"...).
    body = "ANSI escape codes are how terminals do color."
    stub = ChunkyStub(script=[body], chunk=chunk)
    tokens: list[str] = []
    result = LoopController(stub, config=LoopConfig(native_tools=False)).run(
        "what is ANSI?", mode="converse", on_token=tokens.append
    )
    assert result.answer == body
    assert "".join(tokens) == body, chunk


def test_mid_answer_answer_token_is_content_not_a_marker():
    # Only a LEADING marker is protocol. An answer that discusses the token
    # keeps it — `_extract_answer`'s "everything after the marker" would have
    # truncated this to the tail.
    body = 'The loop terminates when the model writes ANSWER: at line start.'
    stub = StubClient(script=[body])
    result = LoopController(stub, config=LoopConfig(native_tools=False)).run(
        "how does the loop end?", mode="converse"
    )
    assert result.answer == body
