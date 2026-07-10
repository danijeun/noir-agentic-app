# Plan — Live Full Thinking Trace of the Agentic Loop (UI/UX)

> **Status (2026-06-30): Phase A + B + C built, green, and verified LIVE.**
> Backend streams reasoning + phase events; frontend shows a collapsed-by-default
> "Thinking" panel that reveals the trace on click, with a "Thought for Ns"
> duration once finished. 178 backend tests pass (one new), frontend typechecks +
> builds, and a live run against api.oppyai.com confirms phases fire
> decide→search→read→answer with reasoning feeding the panel.
>
> **Live-verified gotcha (important):** native tool-call ReAct steps must stay
> **NON-streaming**. On a tool step this router does not emit structured
> `tool_calls` over the stream — it leaks the raw qwen markup through the content
> channel — so streaming the decision step loses the tool call and the loop spins
> (search never fires). Fix: the native step runs non-streaming and pushes its
> reasoning trace to `on_reasoning` as ONE chunk on completion (short under
> low_effort anyway); only the tool-less synthesis/answer path streams the trace
> token-by-token. `complete_streaming` still gained `on_reasoning` +
> `forward_content` for that path and the converse/legacy paths.


> Goal: surface the agent's *entire* ReAct loop — its reasoning, its decision to
> search, the search itself, the quarantined results it read, and its synthesis —
> live as it happens and re-openable afterward, with a ChatGPT/Claude-grade UI.
> Privacy boundary unchanged (CLAUDE.md §2): the trace is content-bearing but is
> only ever shown locally over the same-origin localhost bridge, never transmitted.

## 0. Bugfix — "Thinking trace is just ‹…›" (2026-06-30)

Symptom: on **search** turns the Thinking panel showed only its empty placeholder
`…`. Diagnosed to two backend bugs that left every search-turn trace empty
(`thinking=0 chars` on both the decision and synthesis steps); direct-answer
turns were fine (58 chars):

1. **`RouterClient.complete()` discarded the reasoning whenever `content` was
   empty.** That fold-into-content branch exists for the *thinking-OFF* fallback
   (answer arrives in `message.reasoning`), but it misfired on a *thinking-ON
   tool-call* step, where `content` is legitimately empty and `reasoning` is the
   real decision trace. Fixed: keep `reasoning` when the message has `tool_calls`
   (or any non-empty content); only fold when there are neither.
2. **The post-search synthesis trace never stored its reasoning.** The branch
   built `StepTrace(step, visible=answer)` with no `thinking`, and `_synthesize`
   threw `resp.reasoning` away. Fixed: `_synthesize` now returns the trace too,
   and all three call sites persist it into `StepTrace.thinking`.

After the fix, a live search turn shows step 1 "We need to search." + step 2
"We need answer: result was 2-2 draw…" — panel populated live and on reload.

## 1. Research — how ChatGPT & Claude do it

**ChatGPT (o1/o3/o4):**
- A collapsible **"Thinking"** block rendered *above* the answer.
- While reasoning: a **shimmering live label** that changes by phase ("Thinking",
  "Searching the web", "Reading sources") with summarized reasoning text streaming
  underneath, bottom-pinned with a fade.
- When done: collapses to a single quiet line **"Thought for 8s"**, re-expandable.
- Shows summarized reasoning, not raw tokens; tool calls interleaved as steps.

**Claude (extended thinking):**
- A collapsed **"Thinking" pill** above the answer; reasoning is **hidden by
  default** and the user **clicks to expand**. A time counter ("Thought for Ns")
  sits on the pill. Tool use (web search) shown as its own labeled step.

**Refined requirement (this iteration): user-gated live reveal.**
The trace must be **collapsed by default** behind a **"Thinking" button**. Clicking
it reveals the reasoning; if generation is still in flight, the user sees the
tokens **streaming live** and continuing to flow; if it has finished, they see the
full trace. The streaming/accumulation happens **in the background regardless of
panel state** — opening is a pure view toggle, never a re-fetch — so a click
mid-stream catches up instantly and stays live.

**Cross-product survey (digestibleux.com):**
- *ChatGPT & Grok:* collapse when done, manual expand; flashing/changing phase
  label + time counter while thinking.
- *Claude:* hidden by default, expandable; time counter.
- *DeepSeek & Gemini:* stream progressively, no auto-collapse.
- UX insight: **more transparency ≠ better UX** — default to collapsed, let the
  user opt in. This is exactly the requested behavior.

**assistant-ui (already a dependency here):** ships a `Reasoning` primitive
(`ReasoningRoot/Trigger/Content/Text`) that implements *exactly* this pattern —
shimmer "Reasoning" label while `active`, auto-open with bottom-pinned fade
`preview` while `streaming`, auto-collapse when streaming ends, optional duration
in the trigger, and a `ToolGroup` primitive for grouped tool steps. **It is wired
into `thread.tsx` via `GroupedParts` but currently receives no reasoning/tool
parts** — the NOIR runtime feeds each assistant message as a single plain-text
part. This is the central gap and our biggest lever: most of the polished UX is
already written and unused.

Sources: assistant-ui Chain-of-Thought guide
(https://www.assistant-ui.com/docs/guides/chain-of-thought); OpenAI o1 notes
(https://simonwillison.net/2024/Sep/12/openai-o1/); Open WebUI reasoning docs
(https://docs.openwebui.com/features/chat-conversations/chat-features/reasoning-models/).

## 2. Current state (gap analysis)

- `StepTrace` (loop/types.py) already captures per-step `thinking`, `visible`,
  `tool_query`, `tool_reason`, `observation`, `sources`. **But it is only sent at
  the end**, inside the `final` NDJSON event, and rendered post-hoc by
  `RunDetails.tsx` as collapsed `<details>` ("Model reasoning — step N") *below*
  the answer — non-interleaved, not live.
- Live, the UI only gets `status` events (counts/timings text) driving a single
  breathing-dot `WorkingIndicator`. **The reasoning text never streams.**
- `RouterClient.complete_streaming` already separates the reasoning channel from
  content (`reasoning_parts`) but **discards it live** — only the final string is
  returned. The **native ReAct decision step runs fully non-streaming**
  (`_native_step` → `complete()`) because the *content* channel leaks qwen
  tool-call markup. The **reasoning channel is clean** and safe to stream even on
  native steps — key enabler.

## 3. Design

A single **Loop Timeline** rendered above the answer, identical live and on
reload, built from ordered steps. Each step is one of:

- **Reasoning** — a **collapsed "Thinking" button by default** (shimmer phase
  label + live time counter while active). **Clicking it reveals the reasoning**;
  the text streams live (bottom-pinned, fading) if generation is still running, or
  shows the complete trace if done. Streaming accumulates in background state
  whether open or closed — the click is a pure view toggle. Built on the
  assistant-ui `Reasoning` primitive configured `defaultOpen={false}` with the
  streaming-driven auto-open **disabled** (we want user-gated reveal, not
  auto-pop); the `active` shimmer + live bottom-pinned `ReasoningText` still apply
  while open. On completion it stays where the user left it and the label becomes
  "Thought for Ns".
- **Search** — query + reason chip, then the sources read and the quarantined
  summary (reuse RunDetails' Globe/source layout), with a small "quarantined,
  untrusted" badge to teach the privacy model.
- **Answer** — the streamed visible answer (unchanged token stream).

Phase labels mirror the loop's real phases: *Deciding whether to search →
Searching the web → Reading results → Answering*. This makes the `low_effort` /
`fast_react_steps` structure legible (the decision step has the meatiest
reasoning; post-search steps are short).

Doc-excerpt usage, gate decisions, and the `meta` line stay as a quiet
**"Run details"** footer (today's RunDetails, minus the reasoning sections which
move into the timeline).

## 4. Implementation

### Phase A — Backend: stream reasoning + structured step events

1. **Client (`model_client/client.py`):** add an optional
   `on_reasoning: Callable[[str], None]` param to `complete_streaming`; forward
   each reasoning delta to it (already captured in `reasoning_parts`). No new
   egress, no protocol change.
2. **Native step reasoning (`loop/controller.py::_native_step`):** stream the
   step with `complete_streaming`, forwarding **only** the reasoning channel to
   `on_reasoning` while still **buffering content** (held back to avoid leaking
   tool-call markup) and deciding tool-vs-answer at the end exactly as today.
   Falls back to non-streaming if `on_reasoning` is None (tests/eval unchanged).
3. **Loop plumbing:** thread `on_reasoning` and a new
   `on_phase(step:int, phase:str)` callback through `run()` →
   `_native_step`/`_complete`/`_synthesize`. Emit phase at each step boundary.
4. **API (`api/server.py`):** new NDJSON event types on the existing stream:
   - `{"type":"step", "step":n, "phase":"decide|search|read|answer"}`
   - `{"type":"reasoning", "step":n, "text":<delta>}`
   - `{"type":"tool_call", "step":n, "query":…, "reason":…, "kind":…}`
   - `{"type":"tool_result", "step":n, "sources":[…], "summary":…}`
   - existing `token` / `consent_required` / `final` unchanged. `final` still
     carries the authoritative `traces[]` for persistence/reload.
   All content-bearing events are local-display only (same rule as `token`).

### Phase B — Frontend: live structured steps → assistant-ui parts

5. **Runtime (`runtime.tsx`):** accumulate a structured `steps[]` on the
   in-flight assistant `UIMessage` (reasoning text per step, tool calls, phase),
   updated from the new events **continuously, independent of whether any panel is
   open** — so the reasoning is always captured and a mid-stream click reveals a
   live, already-populated, still-growing trace. Keep the answer-token path as-is.
6. **convertMessage:** emit real assistant-ui **parts** — one `reasoning` part
   per reasoning step and tool parts — so the built-in `GroupedParts` →
   `Reasoning`/`ToolGroup` rendering (shimmer, auto-open/collapse, fade preview)
   activates for free. The final answer stays the trailing `text` part.
   *Fallback option if part-plumbing the external store proves fiddly:* render a
   self-contained `LoopTimeline` component above the answer from
   `metadata.custom.steps`, reusing the `Reasoning` primitives directly. Decide
   after a spike; recommended primary path is real parts.
7. **`LoopTimeline` / step components:** reasoning step = `Reasoning` primitive
   wrapped as a **collapsed-by-default "Thinking" button** — pass
   `defaultOpen={false}` and **do not** pass `streaming` to `ReasoningRoot` (that
   prop force-opens; we keep `active` only for the shimmer/label). Open/closed is
   the user's click; when open, `ReasoningText` live-pins to the streaming tail.
   Search step = new `SearchStep` reusing RunDetails' source/summary layout +
   "quarantined" badge. Phase label drives the shimmer text ("Thinking",
   "Searching the web", "Reading results").
8. **Persistence/reload parity:** build the same timeline from stored
   `traces[]` (already persisted) on `switchToThread`, rendered collapsed
   ("Thought for …" style). One component, two data sources (live events vs
   stored traces) normalized to the same `steps[]` shape.
9. **Trim `RunDetails`** to the non-reasoning footer (doc excerpts, gate
   decisions, meta); reasoning + search move into the timeline.

### Phase C — Polish & tests

10. Duration per reasoning step (from `step` latency) shown in the trigger
    ("Thought for Ns"); respect `prefers-reduced-motion` (shimmer/breathe already
    guarded). Collapsed-by-default on reload, auto-expanded live.
11. Backend tests: new events emitted in order; reasoning forwarded;
    non-streaming fallback intact; **egress test stays green** (no new
    destinations). Frontend: timeline renders from both live events and stored
    traces; **panel is collapsed by default**; clicking "Thinking" mid-stream
    reveals already-accumulated reasoning that keeps streaming; closing/reopening
    never drops or re-fetches the trace; label flips to "Thought for Ns" on done.

## 5. Privacy checklist (must hold)

- Thinking trace is content-bearing → **local display only**, streamed over the
  same-origin localhost NDJSON bridge exactly like answer tokens. Never logged,
  never sent to a third party, never in telemetry (`StepRecord` stays
  counts/timings only).
- No new egress destinations; egress allowlist test unchanged and green.
- Quarantined search summaries keep their "untrusted" framing in the UI.

## 6. Risks / decisions

- **Real parts vs custom timeline** (step 6): real assistant-ui parts give the
  polished streaming behavior for free but require feeding the external store
  structured parts instead of plain text — a moderate runtime refactor. Mitigate
  with a short spike; custom `LoopTimeline` is the safe fallback.
- **Native step streaming** must keep buffering content (tool-markup leak) — only
  reasoning is forwarded live; verified against the documented router quirk (§4
  CLAUDE.md). Synthesis/answer streaming is unchanged.
