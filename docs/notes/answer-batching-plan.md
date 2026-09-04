# Final answer arrives in batches, not fluent streaming — research + plan

> **STATUS: IMPLEMENTED 2026-09-01.** P1/P2/P4 landed (`web/src/lib/pacer.ts`,
> wired in `web/src/runtime.tsx`, 8 tests in `web/tests/pacer.test.mjs`).
> **P3 needed no work** — the phase label was already wired to the always-visible
> collapsed Thinking trigger (`thread.tsx:535` -> `ThinkingPanel` `label`), so the
> pre-answer wait is already labelled. Replayed against the measured burst
> schedule: worst mid-answer dead air **1336ms -> 17ms**, biggest single paint
> **33 -> 12 chars**, and the answer still completes **491ms** after the stream
> ends (the finish-mode deadline), so nothing got slower.

**Symptom (2026-09-01).** The Thinking panel streams smoothly, then the final
answer lands in a few big chunks with visible pauses between them.

This is **not** a recurrence of the "waves" bug fixed earlier the same day
(per-token React re-render + a non-streaming polish pass, see
`docs/streaming-plan.md` and the rAF drain pump in `web/src/runtime.tsx`). That
fix is still correct and still needed. The dominant cause has *changed*, so the
old conclusion — "transport is innocent" — no longer holds. This time transport
is exactly where the batching comes from.

## 1. Measurement

Instrumented the live router (`api.oppyai.com`, `nemotron3-nano`) with the real
`SYNTHESIS_PROMPT` and the real quarantine text, timestamping every SSE delta.

**Reasoning streams beautifully. Content does not.**

| channel | frames | span | pattern |
|---|---|---|---|
| `delta.reasoning` | 1093 | 2.2 s → 29.4 s | smooth, continuous |
| `delta.content` | 160 | 26.0 s → 28.7 s | **5 instantaneous bursts** |

Burst structure of one representative run (845 chars total):

```
t=22999ms   134 chars delivered over   4.4ms
t=24648ms   225 chars delivered over   6.7ms
t=26220ms   183 chars delivered over  10.5ms
t=27851ms   257 chars delivered over   6.4ms
t=28103ms    46 chars delivered over   3.4ms
```

Median gap *between* content frames: **0.1 ms**. Median chars per frame: **1–2**.

Read those two numbers together and the picture is unambiguous: the router is
not generating one character every 0.1 ms. It is **buffering a block of output
and flushing it all at once**, roughly every 1.6 s. The per-frame sizes are tiny
and the frames are real, but they all arrive in the same instant.

Reproduced 4 times; the ~1.6–1.7 s inter-burst gap was stable across every run.

**Effective content rate: ~165 chars/s.** That is a perfectly pleasant reading
speed — the information is arriving fast enough. It is arriving *lumpily*.

## 2. Why the existing smoothing does not absorb it

`web/src/runtime.tsx` already has a requestAnimationFrame drain pump, but it is
tuned for a fundamentally different arrival pattern:

```
const DRAIN_FRAMES = 8;   // backlog cleared over ~8 frames (~130 ms)
```

It clears whatever is pending over ~130 ms. Against Super's old
12-chars-every-15 ms delivery that was right. Against a 225-char burst followed
by 1.6 s of silence it does the worst possible thing: it paints the entire burst
in 130 ms, then has nothing to show for the next ~1500 ms. The pump is not
failing — it is faithfully reproducing the lumpiness it was given, because its
drain window is 12x shorter than the gap it needs to cover.

## 3. Why this appeared now

The same `nemotron3-super` → `nemotron3-nano` swap behind
`docs/synthesis-truncation-plan.md`. Super delivered content in a steady
12-chars-per-15 ms trickle (measured 2026-09-01, earlier session); nano delivers
it in ~1.6 s blocks. Block-wise decode is plausibly inherent to the split
architecture — the router decodes what the core returns in batches — and it is
**not something this repo can or should change**: everything goes through the
router by design (CLAUDE.md §2.1), and there is no documented knob for delta
granularity. So the smoothing has to happen on the trusted client, where it
already lives.

Ruled out by measurement, not assumption:
* **The API bridge is innocent.** `server.py:1059-1070` forwards each queue item
  as one NDJSON line with no batching or coalescing; anti-buffering headers
  (`X-Accel-Buffering: no`, `no-transform`) are still in place.
* **The loop is innocent.** `_answer_sink` emits each delta as it arrives.
* **The polish pass is innocent.** Already skipped on the live path.

## 4. Plan

The goal is a display rate that is *smooth*, not one that is fast. The data is
already fast enough; we are re-timing it, never delaying the finish
perceptibly.

### P1 — Rate-paced drain, replacing the fixed 8-frame window  *(the fix)*

In `runtime.tsx`, drain at an estimated characters-per-second rate instead of
"whatever is pending, over 8 frames":

* Track `charsSeen` and the timestamp of the first content token; derive
  `rate = charsSeen / elapsed`, clamped to **[60, 400] chars/s**, seeded at
  ~150 chars/s until there is enough signal (roughly the measured 165).
* Each frame, emit `rate x deltaTime` characters, carrying the fractional
  remainder so slow rates do not round down to zero.
* **Backlog guard:** if `pending` exceeds ~600 chars, raise the rate so the
  backlog clears within ~1.5 s. A long answer must never drift visibly behind
  the model; smoothness loses to latency when they conflict.

### P2 — Finish honestly

* On `final`, do **not** dump the remainder. Keep pumping, but with a deadline:
  clear whatever is left within ~500 ms. The tail is where a snap is most
  visible, and it is also the moment the user is most likely to be reading.
* After the deadline, reconcile to the authoritative final text exactly — the
  streamed text and the stored answer must agree byte for byte (the invariant
  `test_streamed_deltas_reconstruct_the_final_answer_exactly` already pins on
  the backend side).
* On `error` or abort, flush immediately. Correctness beats smoothness.

### P3 — Cover the pre-answer silence

Content does not start until ~23–26 s in, all of it spent reasoning. The
Thinking panel is collapsed by default, so a user who never opens it watches a
still screen for ~25 s and then sees text appear in lumps — which makes the
lumpiness read as worse than it is. Surface the live phase label
(`decide` / `search` / `read` / `answer`, already emitted by `on_phase`) next to
the working indicator. No new data leaves the host; these are local labels.

### P4 — Tests

* Pure-function extraction of the pacing arithmetic (as
  `web/src/lib/resend.ts` did for the rewind math) so it is testable without a
  browser: given a burst schedule, assert no frame emits more than the rate
  allows, that the backlog guard engages above threshold, and that the sum of
  everything emitted equals the input exactly.
* Regression pin for the real pattern: feed the **measured** 5-burst schedule
  above and assert output is spread over at least ~2 s rather than 5 lumps.
* Assert the deadline path: after `final`, everything pending is emitted within
  the deadline and the result equals the final text.

## 5. Explicitly out of scope

* Server-side pacing. It would add latency for every client and put display
  concerns in the privacy-critical bridge.
* Asking the router for finer deltas — no such knob is documented, and
  block-wise decode looks inherent to the split design.
* Reverting the model: `nemotron3-super` is gone from the catalog (404
  `model_not_found`).
