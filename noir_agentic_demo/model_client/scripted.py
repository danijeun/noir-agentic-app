"""Content-keyed offline client, used only to drive the documentation
screenshots (scripts/capture_ui.py).

Why not StubClient's positional script: several model calls happen per user
turn that the caller never sees — the mode router's chit-chat yes/no check runs
first, so a positional script hands the loop the wrong reply and the screenshot
shows the wrong thing. Keying each reply to a substring of the request makes the
script order-independent and therefore stable as the pipeline evolves.

Never reachable against the real router: RouterConfig only builds this when
backend == "stub" and NOIR_STUB_SCRIPT is set.
"""
from __future__ import annotations

from typing import Callable, Iterator

from noir_agentic_demo.model_client.types import (
    CompletionRequest,
    CompletionResponse,
    Usage,
)


class ScriptedClient:
    """Replies are `(when, response)` pairs. The first entry whose `when`
    substring appears in the request (case-insensitively, searched newest
    message first) wins. `when: ""` matches anything and is the fallback."""

    def __init__(self, script: list[tuple[str, CompletionResponse]]) -> None:
        self._script = script
        self.requests: list[CompletionRequest] = []

    def _match(self, req: CompletionRequest) -> CompletionResponse:
        self.requests.append(req)
        haystack = "\n".join(m.content for m in req.messages).lower()
        for when, resp in self._script:
            if not when or when.lower() in haystack:
                return resp
        # No entry matched. A yes/no classifier asks for ~4 tokens; answering
        # "no" keeps a real question out of the small-talk branch.
        if req.max_tokens and req.max_tokens <= 8:
            return CompletionResponse(content="no", finish_reason="stop")
        return CompletionResponse(
            content="ANSWER: (unscripted reply)",
            finish_reason="stop",
            usage=Usage(prompt_tokens=64, completion_tokens=8, total_tokens=72),
        )

    def health(self) -> bool:
        return True

    def health_detail(self, *, deep: bool = True) -> tuple[bool, str]:
        return True, "scripted backend (offline, documentation capture)"

    def complete(self, req: CompletionRequest) -> CompletionResponse:
        return self._match(req)

    def complete_stream(self, req: CompletionRequest) -> Iterator[str]:
        resp = self._match(req)
        for i in range(0, len(resp.content), 8):
            yield resp.content[i : i + 8]

    def complete_streaming(
        self,
        req: CompletionRequest,
        on_token: Callable[[str], None],
        on_reasoning: "Callable[[str], None] | None" = None,
        *,
        forward_content: bool = True,
    ) -> CompletionResponse:
        resp = self._match(req)
        if on_reasoning is not None and resp.reasoning:
            for i in range(0, len(resp.reasoning), 8):
                on_reasoning(resp.reasoning[i : i + 8])
        if forward_content:
            for i in range(0, len(resp.content), 8):
                on_token(resp.content[i : i + 8])
        return resp
