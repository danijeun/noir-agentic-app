"""Frozen interface contracts for all model traffic. Append-only after P0."""
from __future__ import annotations

from typing import Callable, Iterator, Literal, Protocol

from pydantic import BaseModel, Field


class FunctionCall(BaseModel):
    name: str
    arguments: str  # JSON-encoded args, per the OpenAI tool-calling protocol


class ToolCallRef(BaseModel):
    """A native tool call as carried on the wire (request replay + response)."""

    id: str
    type: Literal["function"] = "function"
    function: FunctionCall


class Message(BaseModel):
    # "tool" carries a native tool result back to the model (native tool path);
    # it pairs with an assistant message that set tool_calls.
    role: Literal["system", "user", "assistant", "tool"]
    content: str = ""
    # Set on an assistant message that requested native tool calls.
    tool_calls: list[ToolCallRef] | None = None
    # Set on a tool-result message; matches the assistant tool_call id.
    tool_call_id: str | None = None


# Defaults follow NVIDIA's Nemotron-3-Super-120B recommendation: temperature
# 1.0 / top_p 0.95 across all tasks (top_k unspecified by NVIDIA — we keep a
# mild cap for stability). The old nemotron3-nano split (0.7/0.8 general,
# 0.6/0.95 reasoning) no longer applies.
class SamplingPreset(BaseModel):
    temperature: float = 1.0
    top_p: float = 0.95
    top_k: int = 20


GENERAL_PRESET = SamplingPreset()
REASONING_PRESET = SamplingPreset(temperature=1.0, top_p=0.95, top_k=20)
# Near-deterministic preset for internal yes/no classification calls (mode
# routing). Low temperature kills the flapping that default sampling (0.7)
# causes on a 1-token decision; not temperature 0 (CLAUDE.md §4 — greedy →
# repetition), which doesn't matter for one token but we keep the rule anyway.
CLASSIFIER_PRESET = SamplingPreset(temperature=0.1, top_p=0.9, top_k=5)


class CompletionRequest(BaseModel):
    messages: list[Message]
    max_tokens: int = 1024
    enable_thinking: bool = True
    # Native tool schemas (OpenAI `tools` shape). Confirmed passed through by the
    # router 2026-06-29. When set, the model may answer with tool_calls instead of
    # text; the loop's native path uses this in place of prompted-JSON parsing.
    tools: list[dict] | None = None
    # New on Nemotron-3-Super (confirmed live 2026-06-29): a middle gear between
    # thinking ON and OFF — keeps a short reasoning pass at a fraction of the
    # tokens (~3x fewer in probes). Only meaningful when enable_thinking=True;
    # ignored otherwise. Maps to chat_template_kwargs.low_effort on the router.
    low_effort: bool = False
    stream: bool = False
    sampling: SamplingPreset = Field(default_factory=SamplingPreset)
    logprobs: bool | None = None
    top_logprobs: int | None = None


class Usage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class TokenLogprob(BaseModel):
    token: str
    logprob: float
    top: dict[str, float] = Field(default_factory=dict)


class CompletionResponse(BaseModel):
    content: str
    finish_reason: Literal["stop", "length", "content_filter", "tool_calls"]
    tool_calls: list[ToolCallRef] | None = None
    # Reasoning trace when the model returns it in a separate field (Super emits
    # it there with thinking ON, content staying clean). Empty when reasoning was
    # folded into content (thinking-OFF fallback) so it is never double-counted.
    reasoning: str = ""
    usage: Usage = Field(default_factory=Usage)
    logprobs: list[TokenLogprob] | None = None
    raw: dict = Field(default_factory=dict, repr=False, exclude=True)


class ModelClient(Protocol):
    def complete(self, req: CompletionRequest) -> CompletionResponse: ...

    def complete_stream(self, req: CompletionRequest) -> Iterator[str]: ...

    def complete_streaming(
        self,
        req: CompletionRequest,
        on_token: Callable[[str], None],
        on_reasoning: "Callable[[str], None] | None" = None,
        *,
        forward_content: bool = True,
    ) -> CompletionResponse:
        """Stream the completion, forwarding each raw content delta to on_token,
        and return the assembled CompletionResponse (usage preserved where the
        backend reports it). Lets the live path emit answer tokens as they are
        produced without losing the response object the loop needs.

        on_reasoning, when set, receives each thinking-trace delta for live local
        display (CLAUDE.md §2.4). forward_content=False buffers content instead of
        emitting it (native ReAct steps, whose content channel can leak tool-call
        markup) — reasoning still streams."""
        ...

    def health(self) -> bool: ...

    def health_detail(self) -> tuple[bool, str]: ...
