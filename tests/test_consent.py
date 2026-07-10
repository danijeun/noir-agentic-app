"""Human-in-the-loop search consent (CLAUDE.md §2). When a consent callback is
installed, the search tool proposes the AGENT's history-aware query (condensing
it against the conversation when it still references prior turns), sends exactly
what is approved (no LLM minimization), and still enforces the hard local
sensitivity scan as the non-negotiable egress control."""
from __future__ import annotations

import httpx
import pytest
import respx

from noir_agentic_demo.loop.types import ConsentDecision, ToolCall
from noir_agentic_demo.model_client.stub import StubClient
from noir_agentic_demo.model_client.types import Message
from noir_agentic_demo.tools.brave import ENDPOINT, BraveSearch
from noir_agentic_demo.tools.search_tool import SearchTool

TC = ToolCall(tool="web_search", query="agent generated query", reason="current data")


class ExplodingBrave(BraveSearch):
    def search(self, query, count=5):  # noqa: ANN001
        raise AssertionError(f"Brave was called despite consent block: {query!r}")


@pytest.mark.allow_brave
@respx.mock
def test_consent_sends_agent_query_unchanged():
    captured: list[str] = []

    def responder(request):  # noqa: ANN001
        captured.append(str(request.url.params["q"]))
        return httpx.Response(200, json={"web": {"results": [
            {"title": "T", "url": "https://x.com", "description": "D"}]}})

    respx.get(ENDPOINT).mock(side_effect=responder)
    stub = StubClient(script=["reasoning</think>summary"])  # quarantine only — no condense
    tool = SearchTool(stub, brave=BraveSearch(api_key="k"))
    task = "what was the result?"  # vague user input
    tool._expanded_for = task  # isolate from query expansion
    tool.set_consent(lambda creq: ConsentDecision(approved=True, query=creq.query))

    out = tool.execute(TC, task)
    # the agent's well-formed query is used (not the vague user input), unchanged
    assert captured == ["agent generated query"]
    assert len(stub.requests) == 1  # no condense call — agent query was clean
    assert "summary" in out.observation


def test_consent_proposes_user_input_for_context():
    seen: list = []
    stub = StubClient()
    tool = SearchTool(stub, brave=ExplodingBrave(api_key="x"))
    tool.set_consent(lambda creq: (seen.append(creq), ConsentDecision(
        approved=False, query=""))[1])
    tool.execute(TC, "what was the result?")
    assert seen[0].query == "agent generated query"  # proposed = agent query
    assert seen[0].user_input == "what was the result?"  # shown for context


@pytest.mark.allow_brave
@respx.mock
def test_consent_condenses_query_that_references_history():
    captured: list[str] = []

    def responder(request):  # noqa: ANN001
        captured.append(str(request.url.params["q"]))
        return httpx.Response(200, json={"web": {"results": [
            {"title": "T", "url": "https://x.com", "description": "D"}]}})

    respx.get(ENDPOINT).mock(side_effect=responder)
    # agent query still references the conversation ("its") -> condense fires
    stub = StubClient(script=["France population 2026", "reasoning</think>summary"])
    tool = SearchTool(stub, brave=BraveSearch(api_key="k"))
    task = "and what about its population?"
    tool._expanded_for = task
    tool.set_history([
        Message(role="user", content="what is the capital of France?"),
        Message(role="assistant", content="Paris."),
    ])
    refer_tc = ToolCall(tool="web_search", query="its population", reason="r")
    tool.set_consent(lambda creq: ConsentDecision(approved=True, query=creq.query))

    tool.execute(refer_tc, task)
    # the condensed standalone query went to Brave, not the referential one
    assert captured == ["France population 2026"]
    assert "its population" not in captured


def test_consent_decline_skips_brave_and_router():
    stub = StubClient()
    tool = SearchTool(stub, brave=ExplodingBrave(api_key="x"))
    tool.set_consent(lambda creq: ConsentDecision(approved=False, query=""))

    out = tool.execute(TC, "any task")
    assert "DECLINED" in out.observation
    assert len(stub.requests) == 0  # verbatim path makes no gate/minimize call


def test_consent_never_asked_when_query_is_sensitive():
    asked: list = []
    stub = StubClient()
    tool = SearchTool(stub, brave=ExplodingBrave(api_key="x"))

    def cb(creq):  # noqa: ANN001
        asked.append(creq)
        return ConsentDecision(approved=True, query=creq.query)

    tool.set_consent(cb)
    secret_tc = ToolCall(tool="web_search", query="the password is hunter2", reason="r")
    out = tool.execute(secret_tc, "harmless task")
    assert "DENIED" in out.observation
    assert asked == []  # hard scan denies before the user is ever prompted


def test_consent_edited_query_with_pii_is_denied():
    stub = StubClient()
    tool = SearchTool(stub, brave=ExplodingBrave(api_key="x"))
    # User edits a secret into the box — the final text is re-scanned.
    tool.set_consent(lambda creq: ConsentDecision(approved=True, query="leak a@b.com"))

    out = tool.execute(TC, "harmless task")
    assert "DENIED" in out.observation


@pytest.mark.allow_brave
@respx.mock
def test_consent_records_decision_in_audit():
    respx.get(ENDPOINT).mock(return_value=httpx.Response(200, json={"web": {"results": [
        {"title": "T", "url": "https://x.com", "description": "D"}]}}))
    stub = StubClient(script=["reasoning</think>summary"])
    tool = SearchTool(stub, brave=BraveSearch(api_key="k"))
    task = "world cup final score"
    tool._expanded_for = task
    log = tool.gates.begin_audit()
    tool.set_consent(lambda creq: ConsentDecision(approved=True, query=creq.query))

    tool.execute(TC, task)
    assert len(log) == 1
    assert log[0].allowed and log[0].minimal_query == "agent generated query"
