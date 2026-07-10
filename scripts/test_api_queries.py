"""Live API test queries — sanity-check that the Neural Crypto router is
answering correctly with the configured key/model.

Runs a small suite of representative queries against the real router (via the
same ModelClient the app uses, so it exercises auth + model id + the thinking /
low-effort / streaming / native-tool paths). Prints a per-check PASS/FAIL table
and exits non-zero if anything failed — safe to wire into a smoke gate.

Usage:
    NOIR_BACKEND=router NOIR_API_KEY=sk-... python scripts/test_api_queries.py
    # or, if .env is already populated:
    python scripts/test_api_queries.py

Privacy: queries are benign, non-sensitive test strings; no user/prompt content
is logged beyond these fixed probes. The key is never printed in full.
"""
from __future__ import annotations

import sys
import time

from noir_agentic_demo.model_client.types import CompletionRequest, Message
from noir_agentic_demo.router_cfg.config import RouterConfig


def _mask(key: str) -> str:
    return f"{key[:6]}…{key[-4:]} (len={len(key)})" if key else "<empty>"


class Results:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def check(self, name: str, ok: bool, detail: str) -> None:
        self.rows.append((name, ok, detail))
        mark = "PASS" if ok else "FAIL"
        print(f"  [{mark}] {name}: {detail}")

    @property
    def failed(self) -> int:
        return sum(1 for _, ok, _ in self.rows if not ok)


def main() -> int:
    cfg = RouterConfig()
    key = cfg.api_key.get_secret_value()
    print("=" * 70)
    print(f"NOIR API test queries  (backend={cfg.backend}  model={cfg.model})")
    print(f"base_url={cfg.base_url}")
    print(f"key={_mask(key)}")
    print("=" * 70)

    client = cfg.make_client()
    r = Results()

    # 0. Liveness / auth — /v1/models via the SDK.
    ok, detail = client.health_detail()
    r.check("health (auth + reachability)", ok, detail)
    if not ok:
        print("\nRouter not reachable / key rejected — stopping early.")
        return 1

    # 1. Basic chat (thinking OFF) — deterministic factual answer.
    t0 = time.time()
    resp = client.complete(CompletionRequest(
        messages=[Message(role="user", content="What is the capital of France? Answer with one word.")],
        max_tokens=32, enable_thinking=False,
    ))
    dt = time.time() - t0
    r.check(
        "chat: factual (thinking OFF)",
        "paris" in resp.content.lower() and resp.finish_reason == "stop",
        f"{resp.content.strip()!r} finish={resp.finish_reason} "
        f"tokens={resp.usage.total_tokens} {dt:.1f}s",
    )

    # 2. Arithmetic — catches a wrong/garbled model.
    resp = client.complete(CompletionRequest(
        messages=[Message(role="user", content="Compute 17 * 23. Reply with only the number.")],
        max_tokens=32, enable_thinking=False,
    ))
    r.check(
        "chat: arithmetic",
        "391" in resp.content,
        f"{resp.content.strip()!r} (expected 391)",
    )

    # 3. Thinking ON — reasoning trace should land in the separate field.
    resp = client.complete(CompletionRequest(
        messages=[Message(role="user", content="A bat and ball cost $1.10. The bat costs $1 more than the ball. How much is the ball? Answer with the amount.")],
        max_tokens=512, enable_thinking=True,
    ))
    r.check(
        "thinking ON: reasoning field populated",
        bool(resp.reasoning.strip()),
        f"reasoning={len(resp.reasoning)} chars, content={resp.content.strip()[:60]!r}",
    )
    r.check(
        "thinking ON: correct answer (0.05)",
        "0.05" in resp.content or "5 cent" in resp.content.lower() or ".05" in resp.content,
        f"content={resp.content.strip()[:80]!r}",
    )

    # 4. Low-effort middle gear — should still answer, ideally fewer reasoning tokens.
    resp = client.complete(CompletionRequest(
        messages=[Message(role="user", content="Name one primary color. One word.")],
        max_tokens=256, enable_thinking=True, low_effort=True,
    ))
    r.check(
        "low_effort variant answers",
        resp.finish_reason == "stop" and bool(resp.content.strip()),
        f"{resp.content.strip()[:40]!r} reasoning_tokens≈{resp.usage.completion_tokens}",
    )

    # 5. Streaming — deltas arrive and assemble.
    chunks: list[str] = []
    for d in client.complete_stream(CompletionRequest(
        messages=[Message(role="user", content="Count from one to five, space separated.")],
        max_tokens=64, enable_thinking=False, stream=True,
    )):
        chunks.append(d)
    streamed = "".join(chunks)
    r.check(
        "streaming: deltas received",
        len(chunks) >= 1 and any(n in streamed for n in ("5", "five")),
        f"{len(chunks)} deltas, text={streamed.strip()[:50]!r}",
    )

    # 6. Native tool calling — model should request the tool for a live-data question.
    weather_tool = [{
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get the current weather for a city.",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string"}},
                "required": ["city"],
            },
        },
    }]
    try:
        resp = client.complete(CompletionRequest(
            messages=[Message(role="user", content="What's the weather in Tokyo right now? Use the tool.")],
            max_tokens=256, enable_thinking=False, tools=weather_tool,
        ))
        got_tool = bool(resp.tool_calls) and resp.tool_calls[0].function.name == "get_weather"
        r.check(
            "native tool calling",
            got_tool or resp.finish_reason == "tool_calls",
            f"tool_calls={[tc.function.name for tc in (resp.tool_calls or [])]} "
            f"finish={resp.finish_reason}",
        )
    except Exception as exc:  # noqa: BLE001 — router may not support native tools
        # Observed 2026-07-07: hosted router 502s here
        # ("split bridge auto tool calling requires decoder tool_call_parser
        # support"). Report it, don't crash — the loop can fall back to the
        # prompted-parse path (LoopConfig.native_tools=False).
        msg = str(exc).split("message=")[-1][:120]
        r.check("native tool calling", False, f"router error: {msg}")

    print("=" * 70)
    total = len(r.rows)
    print(f"Result: {total - r.failed}/{total} passed"
          + (f"  ({r.failed} FAILED)" if r.failed else "  ✓ all good"))
    print("=" * 70)
    return 1 if r.failed else 0


if __name__ == "__main__":
    sys.exit(main())
