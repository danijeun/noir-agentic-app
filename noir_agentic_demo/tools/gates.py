"""Egress gates (CLAUDE.md §2.2): sensitivity scan → combined necessity+minimal
query. Search query text IS deliberate content egress (risk R4.2) — these gates
are the control, and every allowed query is logged locally for audit.

Tier-2: the necessity judgement and the query-minimization, formerly two serial
router round-trips, are merged into ONE call (`_COMBINED_PROMPT`). The local
regex scan runs FIRST and can deny outright, so a sensitive query costs zero
router calls. The standalone SensitivityGate is kept for the expansion path,
which minimizes model-generated extra queries one at a time."""
from __future__ import annotations

import re
import threading

from noir_agentic_demo.local_cache import BoundedCache
from noir_agentic_demo.loop.types import ToolCall
from noir_agentic_demo.model_client.types import (
    CLASSIFIER_PRESET,
    CompletionRequest,
    Message,
    ModelClient,
)
from noir_agentic_demo.tools.types import GateDecision

_SENSITIVE_PATTERNS = [
    re.compile(r"sk_(?:live|test)_[A-Za-z0-9]+"),
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
    re.compile(r"\b\d{3}[-.]?\d{2}[-.]?\d{4}\b"),  # SSN-like
    re.compile(r"```"),  # code blocks must never leave the bubble
    re.compile(r"\bpassword\b|\bapi[ _-]?key\b|\bsecret\b", re.IGNORECASE),
]


def _scan_sensitive(query: str) -> bool:
    """True if the query trips a hard sensitivity pattern (deny, no router call)."""
    return any(p.search(query) for p in _SENSITIVE_PATTERNS)


_COMBINED_PROMPT = """\
A local assistant wants to issue this web search:
query: {query}
stated reason: {reason}

Do TWO things, each on its own line:
1. NECESSARY: reply "no" ONLY when the answer is a well-known, stable fact that \
any competent assistant already knows reliably — basic geography, arithmetic, \
definitions, famous history, the height of a landmark. Reply "yes" for \
everything else. In particular reply "yes" for SPECIFIC details about a \
particular place, business, product, document or person (street addresses, \
phone numbers, opening hours, which one is nearest or cheapest, specifications, \
staff, affiliations) even though such details do not change often — the \
assistant does not reliably know them, and not knowing is what makes a search \
necessary. Also reply "yes" for anything that changes over time (news, prices, \
schedules, scores, versions, weather, standings). When in doubt reply "yes": an \
unnecessary search costs little, but a blocked search makes a correct answer \
impossible.
2. QUERY: rewrite the query as concise search keywords. REMOVE only personal or \
private details about the user (name, location when irrelevant, emails, \
accounts, health or financial specifics, anything identifying them). KEEP public \
entity names (places, companies, products, public figures, events), dates, \
units, and topic keywords — they are essential for relevant results. If there \
are no personal details, repeat the query unchanged.

Reply with EXACTLY two lines:
NECESSARY: <yes|no>
QUERY: <rewritten keywords>"""

_MINIMIZE_PROMPT = """\
Rewrite this web search query as concise search keywords.
REMOVE only personal or private details about the user (their name, location \
when irrelevant, emails, accounts, health or financial specifics, anything \
identifying them).
KEEP public entity names (places, companies, products, public figures, \
events), dates, units, and the topic keywords — they are essential for \
relevant results. If the query already contains no personal details, return \
it unchanged.

Examples:
Query: how long is the Golden Gate Bridge -> Golden Gate Bridge length
Query: my doctor Sarah Lee said to check aspirin dosage news -> aspirin dosage news
Query: NVDA closing price yesterday -> NVDA closing price yesterday

Query: {query}
Reply with ONLY the rewritten query."""


class SensitivityGate:
    """Standalone sensitivity+minimize used by the search expansion path (which
    minimizes model-generated extra queries individually). The primary tool call
    goes through GatePipeline's merged gate instead."""

    def __init__(self, client: ModelClient) -> None:
        self._client = client
        self._cache: BoundedCache[str, GateDecision] = BoundedCache()

    def check(self, query: str) -> GateDecision:
        return self._cache.get_or_compute(query, lambda: self._check(query))

    def _check(self, query: str) -> GateDecision:
        if _scan_sensitive(query):
            return GateDecision(allowed=False, reason="query contains sensitive content")
        resp = self._client.complete(
            CompletionRequest(
                messages=[Message(role="user", content=_MINIMIZE_PROMPT.format(query=query))],
                max_tokens=64,
                enable_thinking=False,
            )
        )
        minimal = resp.content.strip().strip('"') or query
        return GateDecision(allowed=True, reason="passed sensitivity scan",
                            minimal_query=minimal[:200])


def _parse_combined(content: str, fallback_query: str) -> tuple[bool, str]:
    """Lenient parse of the merged gate's two-line reply. Necessity defaults to
    True when unparseable — the mode router already chose 'search' and the model
    already chose to call the tool, so a missed parse must not silently suppress
    a needed search (a wrong/hallucinated answer is worse than one extra call)."""
    necessary = True
    minimal = fallback_query
    for raw in content.splitlines():
        line = raw.strip().lstrip("12.)-* ").strip()
        low = line.lower()
        if low.startswith("necessary:"):
            necessary = not low.split(":", 1)[1].strip().startswith("no")
        elif low.startswith("query:"):
            q = line.split(":", 1)[1].strip().strip('"')
            if q:
                minimal = q
    return necessary, minimal[:200]


class GatePipeline:
    """Merged egress gate: one local regex scan + one router call that decides
    necessity AND minimizes the query together."""

    def __init__(self, client: ModelClient) -> None:
        self._client = client
        self.sensitivity = SensitivityGate(client)  # public: expansion queries reuse it
        self._cache: BoundedCache[tuple[str, str], GateDecision] = BoundedCache()
        # Per-episode audit log. Each server episode runs in its own thread, so a
        # thread-local collector keeps one user's gate decisions from bleeding
        # into another's (the shared-list-slicing bug). begin_audit() resets it at
        # the start of an episode; the decisions list is read back by the Runner.
        self._audit = threading.local()

    def begin_audit(self) -> list[GateDecision]:
        """Start a fresh per-episode audit log on the current thread and return
        it. Decisions from gate calls on THIS thread are appended to it."""
        log: list[GateDecision] = []
        self._audit.log = log
        return log

    def record(self, decision: GateDecision) -> None:
        """Append an externally-made decision to the current thread's audit log.
        Used by the consent path, which decides allow/deny itself (user consent +
        hard sensitivity scan) rather than going through `run`."""
        log = getattr(self._audit, "log", None)
        if log is not None:
            log.append(decision)

    def run(self, tool_call: ToolCall) -> GateDecision:
        decision = self._cache.get_or_compute(
            (tool_call.query, tool_call.reason), lambda: self._decide(tool_call)
        )
        log = getattr(self._audit, "log", None)
        if log is not None:
            log.append(decision)
        return decision

    def _decide(self, tool_call: ToolCall) -> GateDecision:
        # Hard local scan first — a sensitive query is denied with zero egress
        # AND zero router calls.
        if _scan_sensitive(tool_call.query):
            return GateDecision(allowed=False, reason="query contains sensitive content")
        resp = self._client.complete(
            CompletionRequest(
                messages=[Message(role="user", content=_COMBINED_PROMPT.format(
                    query=tool_call.query, reason=tool_call.reason))],
                max_tokens=96,
                enable_thinking=False,
                # Low-variance sampling (as the mode router's yes/no uses). At the
                # default 1.0/0.95 this gate was measurably STOCHASTIC: the same
                # query ("CityPlex 12 Newark street address") was allowed on some
                # runs and denied on others, so identical questions got different
                # behavior turn to turn. A hard gate must at least be repeatable.
                sampling=CLASSIFIER_PRESET,
            )
        )
        necessary, minimal = _parse_combined(resp.content, tool_call.query)
        if not necessary:
            return GateDecision(allowed=False, reason="answerable without external search")
        return GateDecision(allowed=True, reason="passed necessity + sensitivity scan",
                            minimal_query=minimal)
