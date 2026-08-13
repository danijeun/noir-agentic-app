"""Loop contracts (frozen in P0/P1 — append-only)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from noir_agentic_demo.model_client.types import Usage

# "auto" is the default self-deciding agent: a tool-capable ReAct path that
# settles "do I reliably know this, or must I search?" in-context (CLAUDE.md §3).
# "chat" (answer from own knowledge, no egress) and "search" (always search) are
# manual UI overrides. "converse" (appended P5) is the plain-conversation
# fast-path: greetings, thanks, acknowledgements — no ReAct protocol, no tools.
Mode = Literal["auto", "chat", "search", "converse"]


class ToolCall(BaseModel):
    tool: Literal["web_search"] = "web_search"
    query: str
    # Optional: the native function schema requests it but the model may omit it;
    # it is only used for the consent-modal display and audit, never required.
    reason: str = ""
    # "news" routes to Brave's News endpoint (fresh, dated articles) for current
    # events/headlines/"latest news"; "web" (default) is the general web search.
    # Same Brave host either way — no new egress. The agent picks it; a cue-word
    # fallback in the search tool covers the case where it forgets.
    kind: Literal["web", "news"] = "web"


class ConsentRequest(BaseModel):
    """Search-consent prompt surfaced to the user before any query leaves the
    host. LOCAL DISPLAY ONLY. `query` is the proposed search query — the agent's
    history-aware query, condensed when it still referenced the conversation.
    `user_input` is the user's latest message, shown read-only for context so the
    reformulated query makes sense."""

    query: str
    reason: str
    user_input: str = ""


class ConsentDecision(BaseModel):
    """The user's answer to a ConsentRequest. `query` is the (possibly edited)
    text to search; `auto` grants standing consent for the rest of the
    conversation so the dialog is not shown again."""

    approved: bool
    query: str
    auto: bool = False
    # Why a decision was negative, for the audit trail. A user pressing Cancel
    # and a prompt the browser never answered both arrive here as
    # `approved=False`, but they mean completely different things when reading a
    # trace after the fact — one is the privacy gate working, the other is the
    # UI failing to reach the user (docs/safari-consent-plan.md §0-REV).
    reason: str | None = None


class AgentAction(BaseModel):
    kind: Literal["answer", "tool", "continue"]
    answer: str | None = None
    tool_call: ToolCall | None = None


class StepRecord(BaseModel):
    """Telemetry-safe: counts and timings only — never content (CLAUDE.md §2.4)."""

    step: int
    mode: str
    router_calls: int
    latency_ms: float
    usage: Usage
    action_kind: str
    parse_retries: int = 0


class SourceContext(BaseModel):
    """Per-website context retrieved by a search — LOCAL DISPLAY ONLY."""

    domain: str
    title: str
    snippets: list[str] = []


class ToolResult(BaseModel):
    """Rich tool output: observation feeds the loop; sources feed the UI."""

    observation: str
    sources: list[SourceContext] = []


class StepTrace(BaseModel):
    """LOCAL DISPLAY ONLY — content-bearing. Never serialize into telemetry,
    OTel metrics, or anything that leaves the host (CLAUDE.md §2.4 allows
    local display, not transmission)."""

    step: int
    thinking: str = ""
    visible: str = ""
    tool_query: str | None = None
    tool_reason: str | None = None
    observation: str | None = None
    sources: list[SourceContext] = []


class DocChunkRef(BaseModel):
    """An attached-document excerpt selected for the prompt. LOCAL DISPLAY ONLY."""

    doc: str
    index: int
    text: str
    score: float


class EpisodeResult(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    answer: str
    steps: list[StepRecord]
    traces: list[StepTrace] = []
    doc_chunks: list[DocChunkRef] = []
    return_: float = Field(default=0.0, alias="return")
