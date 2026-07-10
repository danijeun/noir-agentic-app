"""Native tool-calling path (LoopConfig.native_tools=True): the model requests
searches via structured tool_calls and answers in plain text — no ANSWER:/json
parsing. Covers the OpenAI tool protocol replay (assistant.tool_calls + role:tool
result), direct answers, malformed args, and the orphan-safe forced synthesis."""
from __future__ import annotations

import json

from noir_agentic_demo.loop.controller import LoopConfig, LoopController
from noir_agentic_demo.model_client.stub import StubClient
from noir_agentic_demo.model_client.types import (
    CompletionResponse,
    FunctionCall,
    ToolCallRef,
)

NATIVE = LoopConfig(native_tools=True)


def _tool(query="nvda price", id="call_1", args=None):
    arguments = args if args is not None else json.dumps({"query": query, "reason": "r"})
    return CompletionResponse(
        content="", finish_reason="tool_calls",
        tool_calls=[ToolCallRef(id=id, function=FunctionCall(
            name="web_search", arguments=arguments))],
    )


def _answer(text):
    return CompletionResponse(content=text, finish_reason="stop")


def fake_tool(tc, task):
    return "[QUARANTINED] reuters.com: NVDA closed at 100."


def test_native_tool_then_answer():
    stub = StubClient(script=[_tool(), _answer("It closed at $100, per reuters.com.")])
    result = LoopController(stub, tools={"web_search": fake_tool}, config=NATIVE).run(
        "what did nvda close at"
    )
    assert "100" in result.answer
    # step 1 sent the native tools schema + the native system prompt
    assert stub.requests[0].tools is not None
    assert "web_search function" in stub.requests[0].messages[0].content
    # step 2 (answer) replayed the protocol: an assistant tool_call + a tool result
    roles = [(m.role, bool(m.tool_calls), m.tool_call_id) for m in stub.requests[1].messages]
    assert any(r == "assistant" and tc for r, tc, _ in roles)  # assistant w/ tool_calls
    assert any(r == "tool" and cid == "call_1" for r, _, cid in roles)  # tool result


def test_native_direct_answer_no_tool():
    stub = StubClient(script=[_answer("Paris")])
    result = LoopController(stub, config=NATIVE).run("what is the capital of France?")
    assert result.answer == "Paris"
    assert len(result.steps) == 1


def test_native_strips_stray_answer_marker():
    # the model may copy the legacy 'ANSWER:' token from a tool result; strip it.
    stub = StubClient(script=[_answer("ANSWER: 42 is the answer")])
    result = LoopController(stub, config=NATIVE).run("what is 6x7?")
    assert result.answer == "42 is the answer"


def test_native_malformed_args_recovers():
    stub = StubClient(script=[_tool(args="{not json"), _answer("recovered")])
    result = LoopController(stub, tools={"web_search": fake_tool}, config=NATIVE).run(
        "look something up"
    )
    assert result.answer == "recovered"
    # the bad tool_call was closed out with a tool message (protocol stays valid)
    assert any(m.role == "tool" for m in stub.requests[1].messages)


def test_stream_answer_after_search_uses_synthesis_not_native_answer_step():
    # With stream_answer_after_search on (production default in Runner), the step
    # AFTER a search is the streaming, tool-less synthesis — not another native
    # answer step. So the model never needs to emit a 2nd scripted answer: the
    # synthesis call consumes the next script item and its output IS the answer.
    cfg = LoopConfig(native_tools=True, stream_answer_after_search=True)
    stub = StubClient(script=[_tool(), _answer("Synthesized: NVDA $100 per reuters.com.")])
    tokens: list[str] = []
    result = LoopController(stub, tools={"web_search": fake_tool}, config=cfg).run(
        "what did nvda close at", on_token=tokens.append
    )
    assert "100" in result.answer
    # exactly two router calls: the search decision + the streaming synthesis.
    assert len(stub.requests) == 2
    # the synthesis step passed NO tools (it is the tool-less answer path) and
    # streamed its output to on_token.
    assert stub.requests[1].tools is None
    assert "".join(tokens).strip() == result.answer


def test_native_final_step_closes_orphan_and_synthesizes():
    # model keeps calling tools; at the step limit we must close the pending
    # tool_call with a tool message before the synthesis call, or the router
    # rejects the orphaned assistant.tool_calls.
    stub = StubClient(script=[_tool("q1"), _tool("q2"), _answer("synth answer")])
    result = LoopController(
        stub, tools={"web_search": fake_tool}, config=LoopConfig(native_tools=True, L=2)
    ).run("search stuff")
    assert result.answer == "synth answer"
    # terminal call is the synthesis (no tools passed) and well-formed: every
    # assistant tool_call is followed by a matching tool result.
    msgs = stub.requests[-1].messages
    assert stub.requests[-1].tools is None
    open_ids = []
    for m in msgs:
        if m.role == "assistant" and m.tool_calls:
            open_ids += [t.id for t in m.tool_calls]
        elif m.role == "tool":
            assert m.tool_call_id in open_ids  # never an orphan result
            open_ids.remove(m.tool_call_id)
    assert not open_ids  # every tool_call was answered


def test_native_telemetry_has_no_content():
    stub = StubClient(script=[_tool(), _answer("secret-xyz")])
    result = LoopController(stub, tools={"web_search": fake_tool}, config=NATIVE).run(
        "q"
    )
    assert "secret-xyz" not in result.steps[0].model_dump_json()


def _tool_thinking(query="nvda price", reasoning="I should look this up."):
    r = _tool(query=query)
    return r.model_copy(update={"reasoning": reasoning})


def test_reasoning_and_phase_stream_live():
    # The decision step streams its thinking trace to on_reasoning (tagged with
    # the step), and on_phase announces decide → search → read → answer. Content
    # is never leaked through the reasoning sink.
    cfg = LoopConfig(native_tools=True, stream_answer_after_search=True)
    stub = StubClient(script=[
        _tool_thinking(reasoning="Do I know nvda's close? Better search."),
        _answer("NVDA closed at $100 per reuters.com."),
    ])
    reasoning: list[tuple[int, str]] = []
    phases: list[tuple[int, str]] = []
    result = LoopController(stub, tools={"web_search": fake_tool}, config=cfg).run(
        "what did nvda close at",
        on_reasoning=lambda step, text: reasoning.append((step, text)),
        on_phase=lambda step, phase: phases.append((step, phase)),
    )
    assert "100" in result.answer
    # decision-step reasoning streamed, tagged with step 1, and reassembles.
    streamed = "".join(t for s, t in reasoning if s == 1)
    assert "search" in streamed.lower()
    # the answer text never rode the reasoning channel.
    assert "reuters" not in streamed
    # phase order reflects the loop: decide, then search + read on the tool step,
    # then answer on the synthesis step.
    phase_names = [p for _, p in phases]
    assert phase_names[0] == "decide"
    assert "search" in phase_names and "read" in phase_names
    assert phase_names[-1] == "answer"
