# Real-time answer streaming — deep plan

Goal: the answer text renders in the UI **as the model generates it**, on every
path, on every deployment — never "all at once at the end".

## 0. Where we actually stand (audit, 2026-07-09)

The token pipeline already exists end-to-end:

```
router SSE deltas
  → RouterClient.complete_streaming (model_client/client.py:194)
  → LoopController._answer_sink filter (loop/controller.py:450)
  → on_token → events queue → NDJSON {"type":"token"} (api/server.py:724)
  → streamChat reader (web/src/api.ts:232)
  → patchLast({content}) per event (web/src/runtime.tsx:299)
```

Paths that **already stream** token-by-token (native_tools OFF, today's default):

| Path | Mechanism |
|---|---|
| converse | `_complete(react=False)` streams whole reply |
| chat mode (prompted) | streams after the `ANSWER:` marker |
| auto, direct answer (prompted) | reasoning → separate channel; content streams after `ANSWER:` |
| post-search answer | `stream_answer_after_search=True` → `_synthesize` streams |
| forced terminal synthesis | `_synthesize` streams |

Paths/conditions that still deliver **one lump** — these are the work items:

1. **`synthesize_answer` polish** (`loop/controller.py:408-414`): a tool-based
   answer under 200 chars is silently re-synthesized **without `on_token`**;
   the polished text reaches the UI only in the `final` event, visibly
   replacing what streamed. One-lump + flicker.
2. **Native path** (`_native_step`, `loop/controller.py:467`): deliberately
   non-streaming (router leaks qwen tool markup through the content channel);
   a no-search answer is emitted as **one `on_token(answer)` lump**. OFF today
   (502 regression) but must be fixed before native is re-enabled.
3. **Transport buffering on deployments**: localhost is fine, but the AWS/
   Docker deploy (memory: noir-aws-deploy) sits behind a proxy; nginx/ALB
   default buffering holds the whole NDJSON body → the browser gets everything
   at `final`. No anti-buffering headers are set today.
4. **Router burstiness (outside our control)**: the NOIR router's decoder may
   emit content in large bursts. Even a perfect pipeline then *looks* like
   lumps. Only UI-side smoothing fixes the perception.
5. **Frontend render granularity**: one `setMessages` + full markdown re-parse
   per token event; on long answers this janks, and janky rendering reads as
   "not streaming".

## Phase 0 — Diagnose before touching anything ✅ RAN 2026-07-09

Probes: `eval/stream_probe.py` (loop-level, live router) + a raw-HTTP NDJSON
timing client against a local bridge (auth off, scratch conv store) and
through the Vite dev proxy.

**Result: every local hop streams smoothly.** No lump forms anywhere on the
local pipeline:

| Path (live router) | first token | deltas | mean gap | biggest delta |
|---|---|---|---|---|
| chat, loop level | 0.96s | 254 | 24ms | 14 chars |
| auto no-search, loop level | 1.49s | 45 | 24ms | 11 chars |
| auto + search (synthesis), loop | 16.99s | 490 | 26ms | 14 chars |
| chat, direct HTTP `/api/chat` | 1.09s | 200 | 24ms | 15 chars |
| chat, through Vite proxy :5174 | 1.04s | 182 | 23ms | 15 chars |
| search turn, direct HTTP | 15.88s | 420 | 25ms | 13 chars |

Conclusions:

- **Router is NOT bursty** (item 4 downgraded): steady ~10-15-char deltas at
  ~24ms. No frontend typewriter smoothing strictly needed — Phase 3 becomes
  optional polish (rAF batching still worthwhile for render cost).
- **Uvicorn NDJSON hop and Vite proxy do NOT buffer** locally.
- Reasoning streams from ~0.7s on every turn; on a search turn the ANSWER
  itself can't start until synthesis begins (~16s in) — inherent to searching,
  already mitigated by the phase labels + live Thinking panel.
- **Remaining lump suspects, in order:** (1) the AWS/proxied deployment —
  the box (<aws-demo-host>:8000) was UNREACHABLE during this run, so untested;
  Phase 1 headers + proxy config remain the prime fix there. (2) The
  `synthesize_answer` polish path (Phase 2a) for short tool-based answers.
  (3) Browser-side rendering, if the user's lump is observed locally —
  verify in devtools next time it reproduces.

## Phase 1 — Transport hardening (backend, small + safe)

`api/server.py:852`:

```python
return StreamingResponse(
    stream(),
    media_type="application/x-ndjson",
    headers={
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",   # nginx: disable proxy buffering per-response
    },
)
```

- Never add gzip/compression middleware to this app (compression buffers
  streams); leave a comment where middleware is registered (server.py:114).
- Deployment doc + memory update: reverse proxies in front of the bridge need
  `proxy_buffering off;` (nginx) / response streaming enabled (ALB idle
  timeout > consent timeout). Applies to the AWS box.
- Optional if a proxy still holds the first bytes: emit a ~1KB padding/comment
  event right after `start` to cross common buffer thresholds.

## Phase 2 — Kill the remaining one-lump code paths

### 2a. Polish synthesis (the live-path silent replace)

In `LoopController.run` (controller.py:408): when `on_token` is present
(live UI), **skip the polish** — the terminal/streamed answer already reached
the user, and replacing it after the fact is worse UX than a short answer.
Keep the polish for the non-live path (eval/tests, `on_token is None`).
Alternative (rejected): stream the polish behind a new `answer_reset` NDJSON
event — adds a UI contract + visible restart for a rare, marginal case.

### 2b. Native path streaming (pre-work for when the router decoder is fixed)

Replace the non-streaming call in `_native_step` with
`complete_streaming(..., forward_content=False)` plus a **hold-back sniffer**:

- Buffer content deltas until the first non-whitespace run disambiguates:
  starts with `<tool_call`, `<function=`, or `{` → tool step, keep buffering
  (emit nothing, exactly as today).
  Anything else → plain-text answer: flush the buffer to `on_token` and
  forward every subsequent delta live.
- Reasoning channel keeps streaming unconditionally (it is clean today).
- Guarded by a new `LoopConfig.native_stream_answer` flag so the current
  buffered behavior stays the fallback; verify against
  `scripts/diagnose_tool_502.py` once OppyAI redeploys.

### 2c. `_answer_sink` monotonic guard

`controller.py:450`: `_extract_answer` can *shrink* mid-stream (a second
`ANSWER:` occurrence flips it to last-marker/first-paragraph mode), which
desyncs `emitted` and can duplicate or truncate streamed text. Fix: emit only
when the new text is an **extension of what was already emitted**
(`text.startswith(emitted_text)`); on any regression, stop emitting and let
the `final` event carry the authoritative answer.

### 2d. Streamed == final invariant

Test (stub client) per path: concatenation of `on_token` deltas equals
`EpisodeResult.answer` (modulo trailing whitespace). This is what guarantees
the `final` event never visibly rewrites the message — the root cause of
"it appears in one stand" whenever streamed and final text diverge.

## Phase 3 — Frontend smoothness (perceived real-time)

`web/src/runtime.tsx`:

- **Batch renders**: accumulate token deltas in a ref; flush to `patchLast`
  on a `requestAnimationFrame` (or ~33ms timer). Cuts re-render + markdown
  re-parse from per-token to per-frame; identical visual result, no jank.
- **Typewriter smoothing** (the fix for router burstiness, item 4): drain the
  accumulated buffer at a bounded rate (e.g. 2-4 chars per frame, catch-up
  when the backlog exceeds ~300 chars, instant-flush on `final`/`error`/
  abort). A 2s burst of 800 chars then renders as ~1s of visible typing
  instead of one paste. assistant-ui ships a smoothing utility for its own
  runtimes; with our ExternalStoreRuntime we implement the small drain loop
  ourselves in `runTask`.
- `final` handling: if `f.answer` equals the streamed text, don't re-set
  content (avoid a same-text re-render); if it differs (should now be
  impossible per 2d), apply without clearing first.

## Phase 4 — Tests + live verification

- Backend unit tests (stub client): ≥2 distinct token events on every
  streaming path; polish-skip on live path; sink monotonic guard; 2d
  invariant. Egress test stays green (nothing here adds hosts).
- `eval/stream_probe.py` before/after numbers: time-to-first-token and max
  inter-delta gap per mode.
- Manual: `curl -N` line timing on localhost AND the AWS deploy; UI check in
  dev (Vite proxy) and built SPA; Stop-button mid-stream still keeps partial
  text.

## Order & effort

1. Phase 0 (½h) — confirms which lump the user is actually seeing.
2. Phase 1 (½h) — headers + deploy note; likely the fix if it only lumps on AWS.
3. Phase 2a + 2c + 2d (~2h) — small controller edits + tests.
4. Phase 3 (~2-3h) — rAF batching + typewriter drain.
5. Phase 2b (~2h) — parked until the router's decoder tool_call_parser returns.

Privacy: no change to the boundary. Token/reasoning streaming stays on the
same-origin localhost/NDJSON bridge (CLAUDE.md §2.4 — local display only);
no new egress, no new logging.
