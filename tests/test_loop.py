from __future__ import annotations

from noir_agentic_demo.loop.controller import LoopConfig, LoopController
from noir_agentic_demo.loop.parser import ParseFailure, parse_action
from noir_agentic_demo.model_client.stub import StubClient

TOOL_BLOCK = '```json\n{"tool": "web_search", "query": "nvda price", "reason": "current data"}\n```'


def test_answer_on_step_one():
    stub = StubClient(script=["ANSWER: 42"])
    result = LoopController(stub).run("What is 6 times 7?")
    assert result.answer == "42"
    assert len(result.steps) == 1
    assert result.steps[0].action_kind == "answer"


def test_decorated_answer_markers_parse_first_try():
    # The model wraps Markdown around the marker (`**ANSWER:**`, headings,
    # blockquotes). These must parse on the FIRST step — the bare-marker regex
    # used to reject them, sending a good answer into a 4-step reparse spin.
    for marker, body in [
        ("**ANSWER:**", "NOIR resolves the paradox."),
        ("### ANSWER:", "Paris is the capital."),
        ("  ANSWER :  ", "indented and spaced."),
        ("> ANSWER:", "quoted answer."),
        ("__ANSWER:__", "underscore bold."),
    ]:
        action = parse_action(f"{marker}\n{body}")
        assert action.kind == "answer", marker
        assert action.answer == body, marker


def test_decorated_answer_terminates_in_one_step():
    stub = StubClient(script=["**ANSWER:** the result is 42"])
    result = LoopController(stub).run("What is 6 times 7?")
    assert result.answer == "the result is 42"
    assert len(result.steps) == 1
    assert result.steps[0].parse_retries == 0


def test_tool_then_answer():
    calls = []

    def fake_tool(tc, task):
        calls.append(tc.query)
        return "[QUARANTINED SEARCH SUMMARY] price was 100 [END]"

    stub = StubClient(script=[TOOL_BLOCK, "ANSWER: It closed at 100."])
    result = LoopController(stub, tools={"web_search": fake_tool}).run(
        "Search the latest NVDA price"
    )
    assert calls == ["nvda price"]
    assert result.answer == "It closed at 100."
    assert [s.action_kind for s in result.steps] == ["tool", "answer"]


def test_streaming_emits_only_visible_answer_not_thinking_or_tool_json():
    # The decision step streams; only the post-ANSWER visible text reaches the
    # sink — the think-block and the tool JSON of the first step emit nothing.
    tokens: list[str] = []

    def fake_tool(tc, task):
        return "[QUARANTINED SEARCH SUMMARY] price was 100 [END]"

    stub = StubClient(script=[
        TOOL_BLOCK,
        "<think>I should answer now</think>ANSWER: It closed at 100.",
    ])
    result = LoopController(stub, tools={"web_search": fake_tool}).run(
        "search nvda price", on_token=tokens.append
    )
    streamed = "".join(tokens)
    assert streamed == "It closed at 100."
    assert result.answer == "It closed at 100."
    assert "think" not in streamed and "web_search" not in streamed


def test_streaming_converse_streams_whole_reply():
    tokens: list[str] = []
    stub = StubClient(script=["thanks, glad it helped!"])
    result = LoopController(stub).run("thank you", on_token=tokens.append)
    assert "".join(tokens) == "thanks, glad it helped!"
    assert result.answer == "thanks, glad it helped!"


def test_on_step_hook_fires_per_step_with_content_free_records():
    seen = []
    stub = StubClient(script=[TOOL_BLOCK, "ANSWER: done."])

    def fake_tool(tc, task):
        return "[QUARANTINED SEARCH SUMMARY] x [END]"

    LoopController(stub, tools={"web_search": fake_tool}).run(
        "search the latest thing", on_step=seen.append
    )
    assert [r.step for r in seen] == [1, 2]
    # records are telemetry-safe: no prompt/answer content leaks through them
    dumped = " ".join(r.model_dump_json() for r in seen)
    assert "done." not in dumped and "latest thing" not in dumped


def test_malformed_json_recovery():
    stub = StubClient(script=['{"tool": "web_search", "query": 5}', "ANSWER: ok"])
    result = LoopController(stub).run("tell me about cats")
    assert result.answer == "ok"
    assert result.steps[0].parse_retries == 1
    assert result.steps[0].router_calls == 2


def test_step_limit_forces_synthesis():
    # At the step limit the loop no longer bails with a canned message: it forces
    # one synthesis call (low_effort) and returns that best-effort answer.
    # 3 steps x 2 parse attempts each = 6 malformed replies, then the forced
    # synthesis call returns the best-effort answer.
    stub = StubClient(script=["no format here"] * 6 + ["best effort answer"])
    result = LoopController(stub, config=LoopConfig(L=3)).run("tell me about cats")
    assert result.answer == "best effort answer"
    assert len(result.steps) == 3
    # synthesis runs thinking-ON but low_effort (short reasoning, cheap)
    assert stub.requests[-1].enable_thinking is True
    assert stub.requests[-1].low_effort is True


def test_chat_mode_disables_thinking():
    stub = StubClient(script=["ANSWER: hi"])
    LoopController(stub).run("hi")
    assert stub.requests[0].enable_thinking is False


def test_decision_step_thinks_then_extraction_is_low_effort():
    # The know-vs-search DECISION must deliberate: step 1 runs full thinking-ON so
    # the model actually reasons "do I know this, or must I search?" instead of
    # answering stale facts from memory. Only AFTER a search returns does the
    # fast_react_steps lever drop the (mechanical) extraction step to low_effort —
    # reasoning stays ON but short, so it keeps its judgement without the cost.
    def fake_tool(tc, task):
        return "nvda closed at 142 (per reuters.com)"

    stub = StubClient(script=[TOOL_BLOCK, "ANSWER: 142"])
    LoopController(stub, tools={"web_search": fake_tool}).run("look up the latest news")
    assert stub.requests[0].enable_thinking is True  # decision step deliberates
    assert stub.requests[0].low_effort is False  # ...at full effort
    assert stub.requests[1].enable_thinking is True  # extraction still reasons
    assert stub.requests[1].low_effort is True  # ...but briefly (fast lever)


def test_decision_step_thinking_on_even_when_answering_directly():
    # A one-step answer (model decides it already knows) still deliberates: no
    # search has happened, so thinking stays ON for the decision.
    stub = StubClient(script=["ANSWER: Paris"])
    LoopController(stub).run("what is the capital of France?")
    assert stub.requests[0].enable_thinking is True


def test_fast_react_steps_toggle_restores_thinking():
    from noir_agentic_demo.loop.controller import LoopConfig

    stub = StubClient(script=["ANSWER: hi"])
    LoopController(stub, config=LoopConfig(fast_react_steps=False)).run(
        "look up the latest news"
    )
    assert stub.requests[0].enable_thinking is True


def test_telemetry_has_no_content():
    stub = StubClient(script=["<think>secret-reasoning-abc</think>ANSWER: secret-content-xyz"])
    result = LoopController(stub).run("hello")
    dumped = result.steps[0].model_dump_json()
    assert "secret-content-xyz" not in dumped
    assert "secret-reasoning-abc" not in dumped
    assert "hello" not in dumped


def test_trace_captures_thinking_locally():
    stub = StubClient(script=["<think>secret-reasoning-abc</think>ANSWER: hi"])
    result = LoopController(stub).run("tell me about cats")
    assert result.traces[0].thinking == "secret-reasoning-abc"
    assert result.traces[0].visible == "ANSWER: hi"


def test_trace_records_tool_step():
    def fake_tool(tc, task):
        return "[summary] price was 100"

    stub = StubClient(script=[TOOL_BLOCK, "ANSWER: 100"])
    result = LoopController(stub, tools={"web_search": fake_tool}).run(
        "search the latest nvda price"
    )
    t = result.traces[0]
    assert t.tool_query == "nvda price"
    assert t.tool_reason == "current data"
    assert t.observation == "[summary] price was 100"


def test_synthesis_pass_polishes_short_tool_answer():
    from noir_agentic_demo.loop.controller import LoopConfig

    def fake_tool(tc, task):
        return "[summary] price was 100"

    stub = StubClient(script=[TOOL_BLOCK, "ANSWER: 100", "NVDA closed at $100, per the search."])
    result = LoopController(
        stub,
        tools={"web_search": fake_tool},
        config=LoopConfig(synthesize_answer=True),
    ).run("search the latest nvda price")
    assert result.answer == "NVDA closed at $100, per the search."
    # synthesis call runs thinking-ON but low_effort (short reasoning, cheap)
    assert stub.requests[-1].enable_thinking is True
    assert stub.requests[-1].low_effort is True


def _run_schedule_synth(task: str, *, concise: bool):
    """Drive one search episode to the streaming synthesis and return the
    CompletionRequest that produced the final answer (the last stub request)."""
    from noir_agentic_demo.loop.controller import LoopConfig

    def fake_tool(tc, task):
        return "[QUARANTINED SEARCH SUMMARY] Tue-Fri 9:30-5:30; Sat 11-3 [END]"

    stub = StubClient(script=[TOOL_BLOCK, "the hours are ..."])
    LoopController(
        stub,
        tools={"web_search": fake_tool},
        config=LoopConfig(
            stream_answer_after_search=True, concise_schedule_answers=concise
        ),
    ).run(task)
    return stub.requests[-1]


def test_concise_schedule_opt_in_caps_synthesis_for_schedule_query():
    from noir_agentic_demo.loop.controller import LoopConfig
    from noir_agentic_demo.loop.prompts import CONCISE_SCHEDULE_HINT

    cap = LoopConfig().schedule_answer_max_tokens
    req = _run_schedule_synth(
        "what are the opening hours of the Newark Public Library?", concise=True
    )
    # schedule-shaped query + opt-in ON → compact hint appended, lower token cap
    assert CONCISE_SCHEDULE_HINT.strip() in req.messages[-1].content
    assert req.max_tokens == cap


def test_concise_schedule_off_by_default_leaves_synthesis_full():
    from noir_agentic_demo.loop.controller import LoopConfig
    from noir_agentic_demo.loop.prompts import CONCISE_SCHEDULE_HINT

    full = LoopConfig().synthesis_max_tokens
    # same schedule query, opt-in OFF → full-length synthesis, no hint
    req = _run_schedule_synth(
        "what are the opening hours of the Newark Public Library?", concise=False
    )
    assert CONCISE_SCHEDULE_HINT.strip() not in req.messages[-1].content
    assert req.max_tokens == full


def test_concise_schedule_opt_in_ignores_non_schedule_query():
    from noir_agentic_demo.loop.controller import LoopConfig
    from noir_agentic_demo.loop.prompts import CONCISE_SCHEDULE_HINT

    full = LoopConfig().synthesis_max_tokens
    # opt-in ON but a NON-schedule query → untouched (full synthesis, no hint)
    req = _run_schedule_synth("what is the current price of bitcoin?", concise=True)
    assert CONCISE_SCHEDULE_HINT.strip() not in req.messages[-1].content
    assert req.max_tokens == full


def test_synthesis_off_by_default():
    def fake_tool(tc, task):
        return "[summary] data"

    stub = StubClient(script=[TOOL_BLOCK, "ANSWER: 100"])
    result = LoopController(stub, tools={"web_search": fake_tool}).run("search nvda")
    assert result.answer == "100"
    assert len(stub.requests) == 2  # no extra router call


def test_history_replayed_into_context():
    from noir_agentic_demo.model_client.types import Message

    history = [
        Message(role="user", content="How tall is the Eiffel Tower?"),
        Message(role="assistant", content="It is 330 meters tall."),
    ]
    stub = StubClient(script=["ANSWER: It was finished in 1889."])
    LoopController(stub).run("And when was it built?", history=history)
    contents = [m.content for m in stub.requests[0].messages]
    assert "It is 330 meters tall." in contents
    assert contents[-1] == "And when was it built?"


def test_history_trimmed_to_max_turns():
    from noir_agentic_demo.loop.controller import LoopConfig
    from noir_agentic_demo.model_client.types import Message

    history = []
    for i in range(20):
        history.append(Message(role="user", content=f"question {i}"))
        history.append(Message(role="assistant", content=f"answer {i}"))
    stub = StubClient(script=["ANSWER: ok"])
    LoopController(stub, config=LoopConfig(max_history_turns=3)).run("now", history=history)
    contents = [m.content for m in stub.requests[0].messages]
    assert "question 17" in contents and "question 16" not in contents
    assert contents[-1] == "now"


def test_live_task_pinned_under_context_pressure():
    from noir_agentic_demo.loop.controller import LoopConfig
    from noir_agentic_demo.model_client.types import Message

    history = [Message(role="user", content="x" * 8000) for _ in range(10)]
    stub = StubClient(script=["ANSWER: ok"])
    # small reserve to match the deliberately small test budget (the default
    # reserve is sized for the 128K production budget)
    LoopController(
        stub,
        config=LoopConfig(context_token_budget=12_000, min_reserve_tokens=2_048),
    ).run("the live task", history=history)
    contents = [m.content for m in stub.requests[0].messages]
    assert "the live task" in contents  # survived trimming; old history did not
    assert len(contents) < 11


def test_split_thinking_handles_unpaired_close_tag():
    from noir_agentic_demo.loop.parser import split_thinking

    thinking, visible = split_thinking("step by step reasoning\n</think>\nANSWER: 391")
    assert thinking == "step by step reasoning"
    assert visible == "ANSWER: 391"


def test_parser_recovers_answer_from_leaked_reasoning():
    # router sometimes drops </think> entirely: untagged reasoning containing
    # several draft ANSWER: lines arrives as visible text
    leaked = (
        "We need to reply with an answer and include sources.\n\n"
        "ANSWER: draft one.\n\n"
        "But we need to ensure the format. So:\n\n"
        "ANSWER: Game 5 is on June 13, 2026 at 8:30 p.m. ET.\n\n"
        "But we need to ensure we include the sources."
    )
    action = parse_action(leaked)
    assert action.kind == "answer"
    assert action.answer == "Game 5 is on June 13, 2026 at 8:30 p.m. ET."


def test_parser_single_answer_keeps_multiparagraph_body():
    action = parse_action("ANSWER: Lead sentence.\n\n- bullet one\n- bullet two")
    assert action.answer == "Lead sentence.\n\n- bullet one\n- bullet two"


def test_parser_strips_think_blocks():
    action = parse_action("<think>reasoning...</think>\nANSWER: done")
    assert action.kind == "answer" and action.answer == "done"


def test_parser_balanced_braces_without_fence():
    action = parse_action(
        'I will search.\n{"tool": "web_search", "query": "x", "reason": "y"}'
    )
    assert action.kind == "tool" and action.tool_call.query == "x"


def test_parser_failure():
    import pytest

    with pytest.raises(ParseFailure):
        parse_action("just rambling text")


def test_duplicate_query_not_re_executed():
    calls = []

    def fake_tool(tc, task):
        calls.append(tc.query)
        return "[summary] data"

    stub = StubClient(script=[TOOL_BLOCK, TOOL_BLOCK, "ANSWER: done"])
    result = LoopController(stub, tools={"web_search": fake_tool}).run(
        "search the latest nvda price"
    )
    assert calls == ["nvda price"]  # second identical query never hit the tool
    assert result.answer == "done"


def test_search_budget_cap():
    calls = []

    def fake_tool(tc, task):
        calls.append(tc.query)
        return "[summary] data"

    blocks = [
        f'```json\n{{"tool": "web_search", "query": "completely different topic {i} xyz", "reason": "r"}}\n```'
        for i in range(5)
    ]
    stub = StubClient(script=[*blocks, "ANSWER: ok"])
    LoopController(stub, tools={"web_search": fake_tool}).run("search stuff")
    assert len(calls) == 2  # max_searches (balanced budget)


def test_repeated_duplicate_queries_force_final_synthesis():
    def fake_tool(tc, task):
        return "[summary] data"

    # one real search, then the model stubbornly repeats the same query; the
    # loop must stop and force a synthesis instead of spinning to L.
    stub = StubClient(script=[TOOL_BLOCK] * 4 + ["synthesized"])
    result = LoopController(stub, tools={"web_search": fake_tool}).run(
        "search the latest nvda price"
    )
    assert result.answer == "synthesized"
    # forced final well before any spin
    assert len(result.steps) <= 5
    # the terminal call is the synthesis pass (low_effort), not another search
    assert stub.requests[-1].enable_thinking is True
    assert stub.requests[-1].low_effort is True
    assert any(
        "Write the final answer" in m.content for m in stub.requests[-1].messages
    )


def test_final_step_forces_synthesis():
    stub = StubClient(script=["no format"] * 10)
    controller = LoopController(stub, config=LoopConfig(L=2))
    controller.run("tell me about cats")
    final_msgs = [m.content for m in stub.requests[-1].messages]
    assert any("Write the final answer" in c for c in final_msgs)


def test_chat_override_uses_knowledge_prompt_without_search_fewshots():
    # The manual "chat" override must NOT carry the ReAct search scaffolding: the
    # "capital of France" few-shot could collide with replayed history and get
    # copied (the observed bug). The leaner prompt has no such example and no tool.
    # (The default "auto" mode IS tool-capable — see the self-deciding tests.)
    stub = StubClient(script=["ANSWER: cats are mammals"])
    LoopController(stub).run("tell me about cats", mode="chat")
    system = stub.requests[0].messages[0].content
    assert "capital of France" not in system
    assert "web_search" not in system
    assert "no tools" in system.lower()


def test_chat_override_never_invokes_tool_even_if_model_emits_one():
    # Defense in depth: a chat-override turn exposes no tool, so a stray
    # model-emitted tool block must produce zero egress and be redirected to a
    # direct answer.
    calls: list[str] = []

    def fake_tool(tc, task):
        calls.append(tc.query)
        return "Paris"

    stub = StubClient(script=[TOOL_BLOCK, "ANSWER: cats are mammals"])
    result = LoopController(stub, tools={"web_search": fake_tool}).run(
        "tell me about cats", mode="chat"
    )
    assert calls == []  # the tool never fired on a chat-override turn
    assert result.answer == "cats are mammals"


def test_chat_override_follow_up_does_not_search_or_reanswer_prior_turn():
    # Regression for the observed failure: after a "capital of France" turn, a
    # chat-override coding task must not search and must be the pinned latest
    # message, so the model can no longer copy the prior France/Paris turn.
    from noir_agentic_demo.model_client.types import Message

    calls: list[str] = []

    def fake_tool(tc, task):
        calls.append(tc.query)
        return "Paris"

    history = [
        Message(role="user", content="whats the capital of France"),
        Message(role="assistant", content="The capital of France is Paris."),
    ]
    task = "Generate code to swap two nodes in a linked list"
    stub = StubClient(script=[TOOL_BLOCK, "ANSWER: here is the code"])
    LoopController(stub, tools={"web_search": fake_tool}).run(
        task, history=history, mode="chat"
    )
    assert calls == []  # no egress on a chat-override turn, even though model tried
    system = stub.requests[0].messages[0].content
    assert "capital of France" not in system
    assert stub.requests[0].messages[-1].content == task  # latest task pinned last


def test_auto_mode_is_tool_capable_and_self_decides_to_search():
    # The default self-deciding agent: a plain factual task (no search cue, no
    # forced mode) carries the ReAct scaffolding + web_search, so when the model
    # decides it must look something up, the tool fires. This is the inversion
    # that fixes the "result of Uruguay and Cape Verde" miss.
    calls: list[str] = []

    def fake_tool(tc, task):
        calls.append(tc.query)
        return "Cape Verde beat Uruguay 1-0 (per example.com)."

    stub = StubClient(script=[TOOL_BLOCK, "ANSWER: Cape Verde won 1-0"])
    result = LoopController(stub, tools={"web_search": fake_tool}).run(
        "tell me the result of Uruguay and Cape Verde at the world cup"
    )
    system = stub.requests[0].messages[0].content
    assert "web_search" in system  # tool exposed by default
    assert calls == ["nvda price"]  # the model's emitted search actually ran
    assert result.answer == "Cape Verde won 1-0"


def test_system_prompt_contains_date():
    from datetime import date

    stub = StubClient(script=["ANSWER: hi"])
    LoopController(stub).run("tell me about cats")
    assert date.today().strftime("%Y") in stub.requests[0].messages[0].content


def test_system_prompt_has_search_discipline_rules():
    # Regression guard for the self-deciding fixes: the prompt must (1) flag
    # past-tense recurring-event results as a search trap, (2) forbid refusing a
    # current-info request when search is available, and (3) forbid citing a
    # source on a from-memory answer (the fabricated-citation failure).
    from noir_agentic_demo.loop.prompts import SYSTEM_PROMPT

    p = SYSTEM_PROMPT.lower()
    assert "past tense is a trap" in p
    assert "never refuse" in p
    assert "never attach a citation" in p


# --- refusal guard (F4, docs/answer-quality-plan.md) -------------------------
# The failure it exists to catch: a synthesis that says "could not be determined"
# while the facts needed to answer are sitting in the conversation.

_REFUSAL = "The closest theatre could not be determined from the information provided."


def _refusal_episode(script, *, sources, retry=True):
    """One search episode whose streamed synthesis returns `script[1]`.
    `sources` controls whether the tool reported any retrieved source, which is
    the guard's second precondition."""
    from noir_agentic_demo.loop.types import SourceContext, ToolResult

    def fake_tool(tc, task):
        return ToolResult(
            observation="[QUARANTINED SEARCH SUMMARY] City Plex 12 Newark [END]",
            sources=(
                [SourceContext(domain="yelp.com", title="Cinemas", snippets=["City Plex 12"])]
                if sources else []
            ),
        )

    stub = StubClient(script=script)
    result = LoopController(
        stub,
        tools={"web_search": fake_tool},
        config=LoopConfig(stream_answer_after_search=True, refusal_retry=retry),
    ).run("What is the closest movie theatre to NJIT?")
    return result, stub


def test_refusal_with_sources_triggers_one_retry():
    good = "City Plex 12 Newark, per yelp.com; distance not confirmed."
    result, stub = _refusal_episode([TOOL_BLOCK, _REFUSAL, good], sources=True)
    assert result.answer == good
    from noir_agentic_demo.loop.prompts import RESYNTHESIS_NUDGE

    assert RESYNTHESIS_NUDGE.strip()[:40] in stub.requests[-1].messages[-1].content


def test_refusal_without_sources_is_kept():
    # Nothing was retrieved, so the refusal is honest — retrying would only
    # invite the model to invent a candidate.
    result, _ = _refusal_episode([TOOL_BLOCK, _REFUSAL, "invented answer"], sources=False)
    assert result.answer == _REFUSAL


def test_refusal_retry_that_also_refuses_keeps_the_original():
    result, _ = _refusal_episode(
        [TOOL_BLOCK, _REFUSAL, "This also could not be determined."], sources=True
    )
    assert result.answer == _REFUSAL


def test_guard_off_by_default_does_not_retry():
    result, stub = _refusal_episode(
        [TOOL_BLOCK, _REFUSAL, "unused"], sources=True, retry=False
    )
    assert result.answer == _REFUSAL


def test_good_answer_with_unconfirmed_clause_is_not_retried():
    # The F1 synthesis prompt asks for exactly this hedge shape. Matching it
    # would retry good answers, so the cue set must not contain "confirmed".
    from noir_agentic_demo.loop.controller import _is_refusal

    good = (
        "City Plex 12 Newark is the closest, per yelp.com. "
        "The exact distance could not be confirmed from the sources."
    )
    assert not _is_refusal(good, max_chars=900)
    assert _is_refusal(_REFUSAL, max_chars=900)


def test_long_answer_containing_a_refusal_cue_is_not_retried():
    from noir_agentic_demo.loop.controller import _is_refusal

    assert not _is_refusal("x" * 950 + " could not be determined", max_chars=900)
