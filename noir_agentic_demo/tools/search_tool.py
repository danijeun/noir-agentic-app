"""Gated search tool: gates → query expansion → Brave → quarantine → result.
A denied gate returns a refusal observation; Brave is never touched.
The FIRST search of a task is expanded into up to EXPANSION_QUERIES diverse
queries (one slice of the web per query is the classic recall killer); every
expanded query passes the sensitivity gate before it may leave the host."""
from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from typing import Callable

from noir_agentic_demo.loop.prompts import QUERY_CONDENSE_PROMPT
from noir_agentic_demo.loop.types import (
    ConsentDecision,
    ConsentRequest,
    SourceContext,
    ToolCall,
    ToolResult,
)
from noir_agentic_demo.model_client.types import CompletionRequest, Message, ModelClient
from noir_agentic_demo.quarantine.quarantine import Quarantine, _domain
from noir_agentic_demo.tools.brave import BraveSearch
from noir_agentic_demo.tools.gates import GatePipeline, _scan_sensitive
from noir_agentic_demo.tools.types import GateDecision, SearchResult

# A consent callback decides whether (and with what text) a search may leave the
# host. It BLOCKS until the user answers (the server parks the episode thread).
OnConsent = Callable[[ConsentRequest], ConsentDecision]

RESULT_COUNT = 10  # distinct web sources consulted per search
EXPANSION_QUERIES = 2  # extra queries on the first search of a task
# Cue-word fallback for routing to Brave's News endpoint when the agent did not
# set ToolCall.kind="news" itself. Deliberately conservative — only explicit
# news words, NOT "latest"/"today" (which also fit specific-fact queries like
# "latest iPhone price"). The agent's own `kind` is the primary signal.
_NEWS_CUES = re.compile(r"\b(news|headlines?|breaking)\b", re.IGNORECASE)
# Table/list-shaped requests are many-ROW, so the quarantine summarizer must keep
# per-entity data instead of collapsing to ~5 sentences (which made search-mode
# table requests answer "could not be found"). Matched on the user's task text.
_TABULAR_CUES = re.compile(
    r"\b(table|tabular|columns?|spreadsheet|compare|comparison|"
    r"rank(?:ed|ing|s)?|list\s+(?:of|all|the)|top\s+\d+|all\s+\d+)\b",
    re.IGNORECASE,
)
NEWS_FRESHNESS = "pw"  # past week — bias news results toward recent articles
EXPANSION_RESULT_COUNT = 5  # sources fetched per extra query
EXPANSION_MIN_PRIMARY = 5  # skip expansion when the primary search is already rich

# A query that still leans on the conversation (unresolved reference) or is too
# thin to search well triggers the history-aware condense step. A well-formed
# agent query like "France population 2026" matches none of these and is used
# as-is — keeping the common case free (the app's latency optimization).
_REFERENCE_WORDS = re.compile(
    r"\b(it|its|it's|they|them|their|theirs|that|this|these|those|there|he|him|"
    r"his|she|her|hers|the same|the latter|the former|above|previous)\b",
    re.IGNORECASE,
)
_CONDENSE_MIN_WORDS = 2  # 0-1 word queries are too thin to search reliably
_CONDENSE_HISTORY_TURNS = 6  # recent turns given to the condense step

_EXPAND_PROMPT = """\
Generate {n} additional web search queries to broaden coverage for this search \
(today is {date}):
{query}

Rules: one query per line, nothing else. Each must use a different phrasing or \
target a sub-question. 3-8 keywords each. Include the year when relevant. \
Keep entity names. No personal details. If the search is about a "next", \
"upcoming", "latest" or "current" event, target what is scheduled ON OR AFTER \
{date} (e.g. add "schedule {date}", "fixtures today", "this week") — do NOT \
aim at a season opener, a final, or the most famous past instance."""


class SearchTool:
    def __init__(self, client: ModelClient, brave: BraveSearch | None = None) -> None:
        self._client = client
        self.gates = GatePipeline(client)
        self._brave = brave or BraveSearch()
        self._quarantine = Quarantine(client)
        # "task already expanded this episode" — thread-local so concurrent
        # episodes (one server thread each) never share expansion state.
        self._tl = threading.local()

    @property
    def _expanded_for(self) -> str | None:
        return getattr(self._tl, "task", None)

    @_expanded_for.setter
    def _expanded_for(self, value: str | None) -> None:
        self._tl.task = value

    def set_consent(self, cb: "OnConsent | None") -> None:
        """Install (or clear) the per-episode consent callback on THIS thread.
        Thread-local so concurrent episodes (one server thread each) never share
        a callback. When None, search runs unattended through the gate pipeline
        exactly as before — keeping tests/eval and the stub path unchanged."""
        self._tl.consent = cb

    @property
    def _consent(self) -> "OnConsent | None":
        return getattr(self._tl, "consent", None)

    def set_history(self, history: "list[Message] | None") -> None:
        """Stash this episode's prior turns (thread-local) so the consent path's
        query-condense step can resolve references to earlier conversation."""
        self._tl.history = history or []

    @property
    def _history(self) -> "list[Message]":
        return getattr(self._tl, "history", [])

    def execute(self, tool_call: ToolCall, task: str) -> ToolResult:
        if self._consent is not None:
            return self._execute_with_consent(tool_call, task, self._consent)
        decision = self.gates.run(tool_call)
        if not decision.allowed:
            return ToolResult(observation=(
                f"Search request DENIED by privacy gate ({decision.reason}). "
                "Answer from your own knowledge with ANSWER:."
            ))
        query = decision.minimal_query or tool_call.query
        return self._search_and_summarize(query, task, tool_call)

    def _execute_with_consent(
        self, tool_call: ToolCall, task: str, consent: "OnConsent"
    ) -> ToolResult:
        """User-in-the-loop search. The proposed query is the AGENT's query
        (`tool_call.query`), which the ReAct step already formed with full
        conversation history and pronoun resolution — so a follow-up like "and
        its population?" searches for the resolved entity, not the literal words.
        When that query still references the conversation (or is too thin), one
        cheap history-aware condense call rewrites it into a standalone query.
        The user sees their own message for context and may edit before sending;
        what they approve is sent UNCHANGED (no LLM minimization — a product
        decision). The non-negotiable control kept is the hard local sensitivity
        scan (CLAUDE.md §2): a query carrying a key/SSN/email/code block never
        leaves the host, with or without consent."""
        proposed = self._formulate_query(tool_call, task)
        if _scan_sensitive(proposed):
            return self._deny("query contains sensitive content")
        decision = consent(ConsentRequest(
            query=proposed, reason=tool_call.reason, user_input=(task or "").strip()
        ))
        final = (decision.query or proposed).strip()
        if not decision.approved or not final:
            return self._deny(
                decision.reason or "search declined by the user", declined=True
            )
        # The user may have edited a secret into the box — re-scan the final text.
        if _scan_sensitive(final):
            return self._deny("query contains sensitive content")
        self.gates.record(GateDecision(
            allowed=True, reason="approved by user consent", minimal_query=final
        ))
        return self._search_and_summarize(final, task, tool_call)

    def _formulate_query(self, tool_call: ToolCall, task: str) -> str:
        """Pick the consent-modal query. Prefer the agent's history-aware query;
        condense it against the conversation only when it still references prior
        turns or is too thin (hybrid: free in the common case)."""
        agent_q = (tool_call.query or "").strip()
        proposed = agent_q or (task or "").strip()
        if self._needs_condense(proposed):
            return self._condense(task or proposed) or proposed
        return proposed

    @staticmethod
    def _needs_condense(query: str) -> bool:
        return (
            len(query.split()) < _CONDENSE_MIN_WORDS
            or bool(_REFERENCE_WORDS.search(query))
        )

    def _condense(self, task: str) -> str:
        """One thinking-off router call: recent history + latest message → a
        standalone search query. No egress (router only); runs before consent,
        like the old gate minimization did."""
        recent = self._history[-_CONDENSE_HISTORY_TURNS:]
        history_text = "\n".join(f"{m.role}: {m.content}" for m in recent) or "(none)"
        resp = self._client.complete(
            CompletionRequest(
                messages=[Message(role="user", content=QUERY_CONDENSE_PROMPT.format(
                    history=history_text, task=task))],
                max_tokens=48,
                enable_thinking=False,
            )
        )
        return resp.content.strip().strip('"').splitlines()[0].strip() if resp.content.strip() else ""

    def _deny(self, reason: str, *, declined: bool = False) -> ToolResult:
        self.gates.record(GateDecision(allowed=False, reason=reason))
        if declined:
            return ToolResult(observation=(
                "Search was DECLINED by the user. Answer from your own knowledge "
                "with ANSWER:."
            ))
        return ToolResult(observation=(
            f"Search request DENIED by privacy gate ({reason}). "
            "Answer from your own knowledge with ANSWER:."
        ))

    def _search_and_summarize(
        self, query: str, task: str, tool_call: ToolCall
    ) -> ToolResult:
        # News vs. web: the agent's chosen kind, or an explicit news cue word.
        # News routes to Brave's News endpoint (fresh dated articles) — the fix
        # for "latest X news" returning section landing pages with no content.
        news = self._is_news(tool_call, query)
        results = self._fetch(query, RESULT_COUNT, news=news)
        # Expand only on the FIRST search of a task AND only when the primary
        # result set is thin — a rich set already gives the summarizer enough,
        # and expansion costs a model call + extra Brave calls + a bigger blob
        # to summarize (the latency we are cutting). One slice of the web is the
        # classic recall killer only when that slice is small.
        if self._expanded_for != task:
            self._expanded_for = task
            if len(results) < EXPANSION_MIN_PRIMARY:
                results = self._merge(results, self._expanded_results(query, news=news))
        if not results:
            return ToolResult(observation=(
                "Search returned no results. Answer from your own knowledge with ANSWER:."
            ))
        sources = [
            SourceContext(
                domain=_domain(r.url),
                title=r.title,
                snippets=[s for s in [r.snippet, *r.extra_snippets] if s],
            )
            for r in results
        ]
        # Resolve temporal references BEFORE the summarizer sees the question:
        # with thinking off the nano model cannot map "next"/"latest" onto
        # concrete dates itself, but it extracts well when the question is
        # explicit. The agent's own query + reason carry that specificity.
        question = (
            f"{task}\n(Today is {date.today().isoformat()} — resolve relative "
            f"terms like 'next', 'latest' or 'current' against this date. "
            f"This search was issued for: {tool_call.query} — {tool_call.reason}.)"
        )
        return ToolResult(
            observation=self._quarantine.summarize(
                results, question, news=news, tabular=self._is_tabular(task)
            ),
            sources=sources,
        )

    @staticmethod
    def _is_news(tool_call: ToolCall, query: str) -> bool:
        return getattr(tool_call, "kind", "web") == "news" or bool(
            _NEWS_CUES.search(query)
        )

    @staticmethod
    def _is_tabular(task: str) -> bool:
        # Detected on the user's task (their actual ask), not the minimized query
        # — the query strips exactly the "make a table of…" framing we need here.
        return bool(_TABULAR_CUES.search(task))

    def _fetch(self, query: str, count: int, *, news: bool) -> list[SearchResult]:
        """One channel selector: news endpoint (fresh, dated) or web. Same Brave
        host either way — no new egress."""
        if news:
            return self._brave.search_news(
                query, count=count, freshness=NEWS_FRESHNESS
            )
        return self._brave.search(query, count=count)

    def _expanded_results(self, query: str, *, news: bool = False) -> list[SearchResult]:
        """Generate diverse extra queries; each must clear the sensitivity gate
        (it is still query text leaving the host) before touching Brave."""
        resp = self._client.complete(
            CompletionRequest(
                messages=[Message(role="user", content=_EXPAND_PROMPT.format(
                    n=EXPANSION_QUERIES, date=date.today().isoformat(), query=query))],
                max_tokens=96,
                enable_thinking=False,
            )
        )
        candidates: list[str] = []
        for line in resp.content.strip().splitlines()[:EXPANSION_QUERIES]:
            q = line.strip().strip('"-• ')
            if q and q.lower() != query.lower():
                candidates.append(q)
        if not candidates:
            return []

        # Gate AND fetch each candidate in ONE concurrent worker (was: gate all
        # serially, THEN fetch in parallel). The two serial gate-minimize
        # round-trips (~0.8s each on the live router) were pure stacked latency on
        # the recall-recovery path. Parallelizing is safe: candidates are distinct
        # queries (distinct cache keys — no same-key contention), and
        # `sensitivity.check` appends NOTHING to the audit log, so there is no
        # order/audit dependency to preserve. Privacy is unchanged: every worker
        # runs the SAME gate (hard local sensitivity scan + minimize) BEFORE its
        # query may touch Brave, and the socket-level egress allowlist covers
        # worker threads process-wide. Order is preserved (pool.map); a denied
        # gate or a failing fetch yields [] so it never sinks the search.
        def _gate_and_fetch(q: str) -> list[SearchResult]:
            gate = self.gates.sensitivity.check(q)
            if not gate.allowed:
                return []
            try:
                return self._fetch(
                    gate.minimal_query or q, EXPANSION_RESULT_COUNT, news=news
                )
            except Exception:
                return []

        extra: list[SearchResult] = []
        with ThreadPoolExecutor(max_workers=len(candidates)) as pool:
            for res in pool.map(_gate_and_fetch, candidates):
                extra += res
        return extra

    @staticmethod
    def _merge(primary: list[SearchResult], extra: list[SearchResult]) -> list[SearchResult]:
        seen = {r.url for r in primary}
        return primary + [r for r in extra if r.url not in seen and not seen.add(r.url)]
