"""RouterClient — the ONLY path for model traffic (CLAUDE.md §2.1).
OpenAI SDK pointed at the Neural Crypto router; NOIR-API-KEY auth header."""
from __future__ import annotations

import random
import time
from typing import TYPE_CHECKING, Callable, Iterator

import httpx
import openai

from noir_agentic_demo.model_client.retry import (
    BASE_DELAY,
    MAX_DELAY,
    MAX_RETRIES,
    is_retryable,
    with_retries,
)
from noir_agentic_demo.model_client.types import (
    CompletionRequest,
    CompletionResponse,
    FunctionCall,
    TokenLogprob,
    ToolCallRef,
    Usage,
)

if TYPE_CHECKING:
    from noir_agentic_demo.router_cfg.config import RouterConfig

_FINISH = {"stop", "length", "content_filter", "tool_calls"}


class RouterClient:
    def __init__(self, cfg: "RouterConfig") -> None:
        self._cfg = cfg
        key = cfg.api_key.get_secret_value()
        self._sdk = openai.OpenAI(
            base_url=cfg.base_url,
            api_key=key or "unused",
            default_headers={"NOIR-API-KEY": key},
            max_retries=0,  # retry policy is ours (retry.py), per-docs status matrix
            # Generous read timeout: the model's reasoning streams can stall
            # between deltas. A short timeout is itself a cause of dropped chunked
            # reads, so give the router room before we treat silence as a fault.
            timeout=httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=10.0),
        )

    def _kwargs(self, req: CompletionRequest) -> dict:
        if req.sampling.temperature == 0:
            raise ValueError("temperature 0 (greedy) is forbidden — causes repetition")
        kwargs: dict = {
            "model": self._cfg.model,
            # exclude_none keeps plain messages clean (no null tool_calls /
            # tool_call_id) while carrying the native-tool fields when set.
            "messages": [m.model_dump(exclude_none=True) for m in req.messages],
            "max_tokens": req.max_tokens,
            "temperature": req.sampling.temperature,
            "top_p": req.sampling.top_p,
            "extra_body": {"top_k": req.sampling.top_k},
        }
        if req.tools:
            kwargs["tools"] = req.tools
        if not req.enable_thinking:
            kwargs["extra_body"]["chat_template_kwargs"] = {"enable_thinking": False}
        elif req.low_effort:
            # Confirmed live on nemotron3-super (2026-06-29): keeps reasoning ON
            # but short. Pointless without thinking, so only when enable_thinking.
            kwargs["extra_body"]["chat_template_kwargs"] = {
                "enable_thinking": True,
                "low_effort": True,
            }
        if req.logprobs:
            kwargs["logprobs"] = True
            kwargs["top_logprobs"] = req.top_logprobs or 5
        return kwargs

    def complete(self, req: CompletionRequest) -> CompletionResponse:
        resp = with_retries(lambda: self._sdk.chat.completions.create(**self._kwargs(req)))
        choice = resp.choices[0]
        finish = choice.finish_reason if choice.finish_reason in _FINISH else "stop"
        logprobs = None
        if getattr(choice, "logprobs", None) and choice.logprobs.content:
            logprobs = [
                TokenLogprob(
                    token=t.token,
                    logprob=t.logprob,
                    top={x.token: x.logprob for x in (t.top_logprobs or [])},
                )
                for t in choice.logprobs.content
            ]
        usage = Usage(**resp.usage.model_dump()) if resp.usage else Usage()
        raw_reasoning = getattr(choice.message, "reasoning", "") or ""
        msg_content = choice.message.content or ""
        has_tools = bool(getattr(choice.message, "tool_calls", None))
        if msg_content:
            # Normal: answer in content, reasoning trace separate (thinking ON).
            content, reasoning = msg_content, raw_reasoning
        elif has_tools:
            # Tool-call step (thinking ON): content is LEGITIMATELY empty and
            # `reasoning` is the real decision trace — keep it for display. Folding
            # it into content here (the old behavior) silently discarded the
            # decision reasoning, leaving the UI's Thinking panel empty on every
            # search turn (diagnosed 2026-06-30).
            content, reasoning = "", raw_reasoning
        else:
            # nemotron3-super quirk: with thinking OFF the answer lands in
            # `message.reasoning` and `content` comes back empty. Fold it so
            # chat/converse modes (enable_thinking=False) aren't blank; nothing
            # left to show as a trace.
            content, reasoning = raw_reasoning, ""
        return CompletionResponse(
            content=content,
            finish_reason=finish,
            tool_calls=self._tool_calls(getattr(choice.message, "tool_calls", None)),
            reasoning=reasoning,
            usage=usage,
            logprobs=logprobs,
            raw=resp.model_dump(),
        )

    @staticmethod
    def _tool_calls(raw) -> "list[ToolCallRef] | None":
        """Normalize SDK tool_calls (response or assembled stream) to our type."""
        if not raw:
            return None
        out = [
            ToolCallRef(
                id=tc.id or f"call_{i}",
                function=FunctionCall(
                    name=tc.function.name, arguments=tc.function.arguments or "{}"
                ),
            )
            for i, tc in enumerate(raw)
            if getattr(tc, "function", None) and tc.function.name
        ]
        return out or None

    @staticmethod
    def _raise_for_stream_error(chunk: object) -> None:
        """Surface a mid-stream router failure as a real APIStatusError.

        The router reports a generation failure IN-BAND: the HTTP response is a
        normal 200 stream whose second frame is an error object rather than a
        delta, e.g.

            data: {"choices":[{"delta":{"role":"assistant"},...}]}
            data: {"code":500,"message":"internal server error: bridge
                   apply_core_results staging failed: ... AssertionError: ",
                   "object":"error","type":"InternalServerError"}
            data: [DONE]

        The SDK hands that frame over as a chunk with no `choices`, so every
        reader treated it as "nothing to forward" and the stream ended empty.
        The episode then produced a blank answer with `usage` back-computed from
        an empty string — surfacing to the user as a 0-token, 3.5s
        "(no answer could be synthesized...)" instead of an outage (diagnosed
        2026-07-21, live router returning this for 100% of generations).

        Raising here puts the failure back on the normal path: 5xx is retryable
        (retry.RETRYABLE_STATUS), so `_stream_with_retries` re-issues, and a
        persistent outage reaches the API bridge as an APIStatusError that
        server.py already renders as "router temporarily unavailable"."""
        if getattr(chunk, "choices", None):
            return  # ordinary delta
        is_error = getattr(chunk, "object", None) == "error" or (
            getattr(chunk, "code", None) is not None
            and getattr(chunk, "message", None) is not None
        )
        if not is_error:
            return  # e.g. a usage-only or keep-alive frame
        status = getattr(chunk, "code", None)
        if not isinstance(status, int) or not 400 <= status <= 599:
            status = 500
        # Message text only — codes/messages are router diagnostics, never
        # prompt content (CLAUDE.md §2.4).
        detail = str(getattr(chunk, "message", "") or "router stream error")
        raise openai.APIStatusError(
            detail,
            response=httpx.Response(
                status, request=httpx.Request("POST", "/v1/chat/completions")
            ),
            body=None,
        )

    def _stream_with_retries(
        self, kwargs: dict, on_delta: Callable[[object], bool]
    ) -> None:
        """Open the stream and feed each chunk to on_delta, retrying the WHOLE
        generation on a retryable transport/status fault — but only while no
        visible content has been forwarded yet. The hosted router's "incomplete
        chunked read" can strike mid-iteration (outside the create() call that
        with_retries covers), so the iteration itself must be guarded. on_delta
        returns True when it forwarded visible tokens to the caller; once that
        has happened we cannot safely re-issue (it would duplicate visible
        output), so we let the fault surface rather than corrupt the answer."""
        emitted = False
        for attempt in range(MAX_RETRIES + 1):
            try:
                stream = self._sdk.chat.completions.create(**kwargs)
                for chunk in stream:
                    # An in-band error frame must abort the stream, not be
                    # silently skipped as a chunk with no choices.
                    self._raise_for_stream_error(chunk)
                    emitted = on_delta(chunk) or emitted
                return
            except (openai.APIStatusError, httpx.HTTPStatusError, openai.APIError,
                    httpx.TransportError) as exc:
                if emitted or not is_retryable(exc) or attempt == MAX_RETRIES:
                    raise
                delay = min(BASE_DELAY * 2**attempt, MAX_DELAY)
                time.sleep(delay + random.uniform(0, delay / 2))

    @staticmethod
    def _delta_text(chunk: object, req: CompletionRequest) -> str:
        """Visible answer text from a stream chunk. nemotron3-super emits the
        answer in `delta.content` with thinking ON, but in `delta.reasoning`
        (content empty) with thinking OFF — so chat/converse must read reasoning.
        With thinking ON, reasoning is the trace and must NOT be forwarded."""
        if not chunk.choices:
            return ""
        delta = chunk.choices[0].delta
        if req.enable_thinking:
            return delta.content or ""
        return delta.content or getattr(delta, "reasoning", "") or ""

    def complete_stream(self, req: CompletionRequest) -> Iterator[str]:
        # Buffer to a list so the retry guard can re-issue before the first token
        # reaches the consumer (a generator cannot retry around an already-yielded
        # value). Streaming semantics are preserved: callers still receive deltas.
        kwargs = self._kwargs(req) | {"stream": True}
        out: list[str] = []

        def collect(chunk: object) -> bool:
            text = self._delta_text(chunk, req)
            if text:
                out.append(text)
                return True
            return False

        self._stream_with_retries(kwargs, collect)
        yield from out

    def complete_streaming(
        self,
        req: CompletionRequest,
        on_token: Callable[[str], None],
        on_reasoning: "Callable[[str], None] | None" = None,
        *,
        forward_content: bool = True,
    ) -> CompletionResponse:
        # include_usage asks the router for a terminal usage chunk so streamed
        # steps still report token counts (CLAUDE.md §7). If the backend omits
        # it, we fall back to a rough completion-token estimate below.
        #
        # on_reasoning (optional): forwards each thinking-trace delta as it
        # arrives, so a UI can stream the reasoning live (CLAUDE.md §2.4 — local
        # display only). forward_content=False BUFFERS content instead of emitting
        # it: native ReAct steps use this because the router leaks raw tool-call
        # markup through the content channel, so content can only be emitted once
        # the step is confirmed to be a plain-text answer — the reasoning channel
        # is clean and streams regardless.
        kwargs = self._kwargs(req) | {
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        parts: list[str] = []
        reasoning_parts: list[str] = []
        finish = "stop"
        usage: Usage | None = None
        # Native tool_calls arrive fragmented across deltas, keyed by index:
        # accumulate id/name/arguments per slot, assemble at the end.
        tc_acc: dict[int, dict] = {}

        def handle(chunk: object) -> bool:
            nonlocal finish, usage
            forwarded = False
            if chunk.choices:
                delta = self._delta_text(chunk, req)
                if delta:
                    parts.append(delta)
                    if forward_content:
                        on_token(delta)
                        forwarded = True
                # capture the separate reasoning stream when thinking is ON (it is
                # the trace, not the answer — forwarded to on_reasoning for live
                # display, never to the user-facing answer sink)
                if req.enable_thinking:
                    r = getattr(chunk.choices[0].delta, "reasoning", None)
                    if r:
                        reasoning_parts.append(r)
                        if on_reasoning is not None:
                            on_reasoning(r)
                for tc in getattr(chunk.choices[0].delta, "tool_calls", None) or []:
                    # index can be absent/None on some routers — default to slot 0
                    idx = tc.index if tc.index is not None else 0
                    slot = tc_acc.setdefault(
                        idx, {"id": "", "name": "", "arguments": ""}
                    )
                    if tc.id:
                        slot["id"] = tc.id
                    if tc.function and tc.function.name:
                        slot["name"] = tc.function.name
                    if tc.function and tc.function.arguments:
                        slot["arguments"] += tc.function.arguments
                if chunk.choices[0].finish_reason in _FINISH:
                    finish = chunk.choices[0].finish_reason
            if getattr(chunk, "usage", None):
                usage = Usage(**chunk.usage.model_dump())
            return forwarded

        self._stream_with_retries(kwargs, handle)
        content = "".join(parts)
        tool_calls = [
            ToolCallRef(
                id=s["id"] or f"call_{i}",
                function=FunctionCall(name=s["name"], arguments=s["arguments"] or "{}"),
            )
            for i, s in sorted(tc_acc.items())
            if s["name"]
        ] or None
        if usage is None:  # backend did not report usage on the stream
            usage = Usage(completion_tokens=len(content) // 4,
                          total_tokens=len(content) // 4)
        reasoning = "".join(reasoning_parts) if content else ""
        return CompletionResponse(
            content=content, finish_reason=finish, tool_calls=tool_calls,
            reasoning=reasoning, usage=usage,
        )

    def health(self) -> bool:
        return self.health_detail()[0]

    def health_detail(self, *, deep: bool = True) -> tuple[bool, str]:
        # The hosted router does not expose /healthz (it 404s); /v1/models is the
        # reliable, auth-checked liveness probe through the same SDK path. Returns
        # (ok, human-legible reason) so callers can fail loud — e.g. distinguish a
        # 502 upstream outage (router/core down) from a rejected key. Counts/codes
        # only; never echoes a response body (CLAUDE.md §2.4).
        #
        # `deep` (default ON) additionally runs a 1-token GENERATION. Reachability
        # alone is not health: on 2026-07-21 the router served /v1/models happily
        # while failing 100% of generations ("bridge apply_core_results staging
        # failed ... AssertionError"), so this probe reported green through a total
        # outage. The generation probe is what actually exercises router→core.
        try:
            self._sdk.models.list()
        except openai.APIStatusError as exc:
            status = exc.status_code
            if status in (502, 503, 504):
                return False, (
                    f"router unreachable — gateway returned {status} "
                    "(upstream router/core is down). Retry shortly."
                )
            if status in (401, 403):
                return False, f"router rejected the API key (HTTP {status})."
            return False, f"router error (HTTP {status})."
        except Exception as exc:  # noqa: BLE001 — any failure means "not reachable"
            return False, f"router unreachable — {type(exc).__name__}."

        if not deep:
            return True, "router reachable — API key accepted"
        # Smallest possible generation: 1 token, no thinking, no retries (a health
        # probe must report the CURRENT state, not spend 15s backing off).
        try:
            self._sdk.chat.completions.create(
                model=self._cfg.model,
                messages=[{"role": "user", "content": "ping"}],
                max_tokens=1,
                extra_body={"chat_template_kwargs": {"enable_thinking": False}},
                # Short, bounded: a health probe must answer fast or say "down".
                timeout=httpx.Timeout(connect=5.0, read=20.0, write=10.0, pool=5.0),
            )
        except openai.APIStatusError as exc:
            return False, (
                f"router reachable but GENERATION is failing (HTTP "
                f"{exc.status_code}) — upstream router/core fault. Chat will not work."
            )
        except Exception as exc:  # noqa: BLE001
            return False, (
                f"router reachable but generation failed — {type(exc).__name__}."
            )
        return True, "router reachable — API key accepted, generation OK"
