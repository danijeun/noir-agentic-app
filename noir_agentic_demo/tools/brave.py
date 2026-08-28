"""Brave Search adapter — the single deliberate egress besides the router.
Plain httpx, pinned endpoint, key from env. Note: formal ZDR is a Brave
enterprise-contract option; the demo must say "ZDR-capable provider"."""
from __future__ import annotations

import os

import httpx

from noir_agentic_demo.tools.types import SearchResult

ENDPOINT = "https://api.search.brave.com/res/v1/web/search"
# Same host as ENDPOINT (api.search.brave.com) -> already inside the egress
# allowlist. Returns fresh, dated news ARTICLES (not section landing pages),
# which is what a "latest news" query actually needs (see docs/news-retrieval-
# research.md). Routed to by ToolCall.kind == "news".
NEWS_ENDPOINT = "https://api.search.brave.com/res/v1/news/search"


def _fixture_results() -> list[SearchResult] | None:
    """Canned results from NOIR_SEARCH_FIXTURE, or None when unset.

    Exists so the documentation-screenshot run (scripts/capture_ui.py) can walk
    the whole search path — consent dialog, gate decisions, cited answer —
    without a single packet leaving the host. It can only ever REMOVE egress,
    never add any, and it is off unless the env var is set."""
    path = os.environ.get("NOIR_SEARCH_FIXTURE", "")
    if not path:
        return None
    import json
    from pathlib import Path

    return [SearchResult.model_validate(r) for r in json.loads(Path(path).read_text())]


class BraveSearch:
    def __init__(self, api_key: str | None = None) -> None:
        self._key = api_key or os.environ.get("BRAVE_API_KEY", "")

    def search(self, query: str, count: int = 8) -> list[SearchResult]:
        if (canned := _fixture_results()) is not None:
            return canned[:count]
        # extra_snippets: up to 5 extra excerpts per result — far more context
        # from the SAME pinned endpoint (no new egress). Plan-gated on Brave's
        # side; absent on free tiers, in which case results just lack the field.
        resp = httpx.get(
            ENDPOINT,
            params={"q": query, "count": count, "extra_snippets": "true"},
            headers={"X-Subscription-Token": self._key, "Accept": "application/json"},
            timeout=10,
        )
        resp.raise_for_status()
        items = resp.json().get("web", {}).get("results", [])
        return [self._to_result(item) for item in items[:count]]

    def search_news(
        self, query: str, count: int = 10, freshness: str = "pw"
    ) -> list[SearchResult]:
        """Brave News Search: fresh, dated articles. `freshness` is pd/pw/pm/py
        (default pw = past week). Same host/auth as web search — no new egress.
        The news response nests results at the top level (`results`), not under
        `web`; field mapping is otherwise identical to web."""
        resp = httpx.get(
            NEWS_ENDPOINT,
            params={
                "q": query,
                "count": count,
                "freshness": freshness,
                "extra_snippets": "true",
            },
            headers={"X-Subscription-Token": self._key, "Accept": "application/json"},
            timeout=10,
        )
        resp.raise_for_status()
        items = resp.json().get("results", [])
        return [self._to_result(item) for item in items[:count]]

    @staticmethod
    def _to_result(item: dict) -> SearchResult:
        return SearchResult(
            title=item.get("title", ""),
            url=item.get("url", ""),
            snippet=item.get("description", ""),
            extra_snippets=item.get("extra_snippets", []) or [],
            # news results date via page_age; web via age/page_age.
            age=item.get("page_age") or item.get("age", "") or "",
        )
