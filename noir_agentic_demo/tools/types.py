from __future__ import annotations

from pydantic import BaseModel


class SearchResult(BaseModel):
    title: str
    url: str
    snippet: str
    extra_snippets: list[str] = []
    age: str = ""  # Brave's page age/date hint, e.g. "June 11, 2026" or "2 days ago"


class GateDecision(BaseModel):
    allowed: bool
    reason: str
    minimal_query: str | None = None
