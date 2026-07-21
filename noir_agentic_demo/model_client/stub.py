"""Offline stub backend. Adversarial by default per risk review (R1.2):
scripts can inject malformed JSON, length-truncation, and missing logprobs
so "works on stub" exercises the failure paths, not just the happy path."""
from __future__ import annotations

from typing import Callable, Iterator

from noir_agentic_demo.model_client.types import (
    CompletionRequest,
    CompletionResponse,
    Usage,
)


class StubClient:
    """Deterministic, network-free ModelClient.

    `script`: list of CompletionResponse (or str shorthand) returned in order.
    When exhausted (or no script), echoes a canned answer. Captures every
    request in `requests` so tests can assert on what would be sent.
    """

    def __init__(self, script: list[CompletionResponse | str] | None = None) -> None:
        self._script = list(script or [])
        self.requests: list[CompletionRequest] = []

    def _next(self, req: CompletionRequest) -> CompletionResponse:
        self.requests.append(req)
        if self._script:
            item = self._script.pop(0)
            if isinstance(item, str):
                item = CompletionResponse(content=item, finish_reason="stop")
            return item
        last = req.messages[-1].content if req.messages else ""
        return CompletionResponse(
            content=f"ANSWER: stub response to: {last[:80]}",
            finish_reason="stop",
            usage=Usage(prompt_tokens=len(last) // 4, completion_tokens=16,
                        total_tokens=len(last) // 4 + 16),
        )

    def complete(self, req: CompletionRequest) -> CompletionResponse:
        return self._next(req)

    def complete_stream(self, req: CompletionRequest) -> Iterator[str]:
        resp = self._next(req)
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
        resp = self._next(req)
        # Replay any scripted reasoning trace in chunks for live-display tests.
        if on_reasoning is not None and resp.reasoning:
            for i in range(0, len(resp.reasoning), 8):
                on_reasoning(resp.reasoning[i : i + 8])
        if forward_content:
            for i in range(0, len(resp.content), 8):
                on_token(resp.content[i : i + 8])
        return resp

    def health(self) -> bool:
        return True

    def health_detail(self, *, deep: bool = True) -> tuple[bool, str]:
        # `deep` accepted for signature parity with ModelClient (the offline stub
        # has no router to probe).
        return True, "stub backend (offline)"
