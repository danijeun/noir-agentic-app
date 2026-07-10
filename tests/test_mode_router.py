from __future__ import annotations

from noir_agentic_demo.mode_router.router import ModeRouter
from noir_agentic_demo.model_client.stub import StubClient


def test_real_tasks_route_to_auto_without_llm():
    # The upfront search/chat classifier is gone: every real task routes to the
    # self-deciding "auto" agent, which owns the know-vs-search decision in-loop.
    # This covers the exact live failure ("result of Uruguay and Cape Verde").
    router = ModeRouter()  # no client — pure routing, no LLM calls
    for q in [
        "tell me the result of Uruguay and Cape Verde at the world cup",
        "when is the next nba finals game?",
        "who won the match tonight?",
        "what is the capital of France?",
        "is that library still maintained?",
    ]:
        assert router.classify(q) == "auto", q


def test_real_task_makes_no_classifier_call():
    # No time-sensitivity round-trip anymore. A non-chitchat task that clears the
    # converse fast-path must not cost any router call — the agent decides later.
    stub = StubClient(script=["no"])  # chitchat check (only LLM call possible)
    assert ModeRouter(stub).classify("when do the playoffs start?") == "auto"
    assert len(stub.requests) == 1  # just the chitchat check
    assert all(r.enable_thinking is False for r in stub.requests)


def test_short_factual_question_routes_to_auto_not_converse():
    # chitchat check says "no" -> the self-deciding agent, not converse.
    stub = StubClient(script=["no"])
    assert ModeRouter(stub).classify("what is the capital of France?") == "auto"


def test_llm_fallback_routes_open_smalltalk_to_converse():
    # non-English / open small talk the regex can't catch -> LLM says chitchat
    for q in ["como fue tu dia", "how was your day"]:
        stub = StubClient(script=["yes"])
        assert ModeRouter(stub).classify(q) == "converse", q
        assert len(stub.requests) == 1
        assert stub.requests[0].enable_thinking is False


def test_chitchat_check_skipped_for_long_inputs():
    # long task input must not trigger any router call: it clears the converse
    # length gate and goes straight to "auto" (the agent decides later).
    stub = StubClient(script=[])
    long_task = "please summarize " + "x" * 90
    assert ModeRouter(stub).classify(long_task) == "auto"
    assert len(stub.requests) == 0  # no classifier call at all


def test_pleasantries_route_to_converse():
    router = ModeRouter()  # regex only — no router call needed for small talk
    for q in [
        "good job",
        "good job!",
        "thanks",
        "thank you so much",
        "thanks for the help",
        "hi",
        "hey claude",
        "lol",
        "ok",
        "got it, thanks",
        "nice work man",
        "perfect",
    ]:
        assert router.classify(q) == "converse", q


def test_converse_does_not_swallow_real_questions():
    router = ModeRouter()  # no client — chitchat check skipped, real tasks -> auto
    # starts with a pleasantry word but actually carries a task — must NOT converse
    assert router.classify("ok so when is the next game?") == "auto"
    assert router.classify("thanks, please explain how TLS works") == "auto"
    # long greetings that smuggle a request stay on a real (self-deciding) path
    assert router.classify("hi, what is the capital of France?") == "auto"


def test_converse_path_skips_protocol_and_tools(monkeypatch):
    from noir_agentic_demo.loop.controller import LoopController

    stub = StubClient(script=["You're very welcome! Anything else I can help with?"])
    called = {"n": 0}

    def fake_tool(tc, task):
        called["n"] += 1
        return "should never run"

    result = LoopController(stub, tools={"web_search": fake_tool}).run("good job")
    assert result.answer == "You're very welcome! Anything else I can help with?"
    assert called["n"] == 0  # no tool use
    assert len(result.steps) == 1
    assert result.steps[0].mode == "converse"
    assert result.steps[0].parse_retries == 0  # no reparse spin
    assert stub.requests[0].enable_thinking is False


def test_converse_prompt_has_language_and_no_emoji_directives():
    from noir_agentic_demo.loop.prompts import CONVERSE_SYSTEM_PROMPT

    p = CONVERSE_SYSTEM_PROMPT.lower()
    assert "same language" in p
    assert "do not use emojis" in p
    assert "ai assistant" in p  # honest self-reference guidance


def test_classifier_never_emits_search_or_chat_itself():
    # Regression guard for the v3 inversion: the router only ever returns
    # "converse" or "auto" on its own. "chat"/"search" exist solely as manual
    # overrides applied in the runner, never chosen by the classifier.
    router = ModeRouter()
    for q in [
        "search the latest news",
        "current bitcoin price right now",
        "explain how TLS works step by step",
        "what is 2 + 2?",
    ]:
        assert router.classify(q) in ("converse", "auto"), q
