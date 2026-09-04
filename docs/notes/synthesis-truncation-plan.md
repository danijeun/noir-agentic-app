# Empty answer after a successful search — research + plan

> **STATUS: IMPLEMENTED 2026-09-01.** P1-P4 all landed; 411 backend tests pass.
> Verified live against api.oppyai.com: the reported query now answers
> "around 159.75 yen per US dollar (per reuters.com)" in 2 steps,
> finish_reason=stop on both.

**Symptom (2026-09-01).** "what is the current value of the yen" ran a clean
episode: consent granted, 10 sources fetched, a 5-fact quarantine summary
produced with the rate in it — and the answer rendered as
`(no answer could be synthesized from the information gathered)`.
2 steps, 6723 tokens, 45.8 s. The Thinking panel was full.

## 1. Root cause — MEASURED, not inferred

`_synthesize()` returned an empty string, so
`controller.py:396` fell through to its placeholder.

It was empty because **the model spent the entire output budget on reasoning
and was cut off before it emitted any content.** Reproduced live against
`api.oppyai.com` with the real `SYNTHESIS_PROMPT` and the real quarantine text:

| max_tokens | finish_reason | completion | reasoning | content |
|---|---|---|---|---|
| **1536** (current `synthesis_max_tokens`) | **length** | 1536 | 5026 ch | **truncated / empty** |
| 4096 | stop | 1540 | 4112 ch | 766 ch — a correct, cited answer |

The prompt was 904 tokens; 904 + 1536 ≈ the 6723 the UI reported across two
steps. The numbers line up exactly.

**Why now: this is fallout from yesterday's `nemotron3-super` → `nemotron3-nano`
switch.** Every output budget in the loop was tuned for Super, where
`low_effort` cut reasoning ~3× (CLAUDE.md §4, probed 2026-06-29). On nano
`low_effort` helps far less — measured on the same synthesis call:

* `low_effort` → 1144 completion tokens
* full thinking → 1794 completion tokens

So nano needs ~1100–1800 tokens *before the first content token*. A 1536 cap
lands inside the variance band: the turn succeeds or returns nothing depending
on how long nano happens to deliberate. That is exactly the intermittency here.

Reasoning tokens count against `max_tokens` — there is no separate reasoning
budget on this router (CLAUDE.md §4: "No `reasoning_budget` exists").

## 2. Two aggravating defects found alongside it

**2a. The loop never checks `finish_reason`.** `_synthesize` reads
`resp.content`, gets `""`, and reports failure. It cannot tell "the router had
nothing to say" from "I cut the model off mid-thought" — which are opposite
problems with opposite fixes. The codebase already knows this distinction:
`quarantine.py:299` guards precisely this case
(`finish_reason == "length" and "</think>" not in content → unusable`). The
loop simply never got the same guard.

**2b. The refusal guard cannot catch its own placeholder.** Verified:

```
_is_refusal("(no answer could be synthesized from the information gathered)",
            max_chars=600)  ->  False
```

`_guard_refusal` is the designed last line of defence for "we have the facts but
produced no answer" (docs/answer-quality-plan.md §1), and this string slips past
its cue regex. Even if it had fired, the nudge retry re-enters `_synthesize`
with the *same* 1536 cap and would truncate again.

**2c. Other budgets on the same cliff.** `schedule_answer_max_tokens = 400`
runs thinking-ON + low_effort, where nano's reasoning alone is 1100+ tokens —
that path cannot currently return anything on nano. The search preset's
`max_tokens = 2048` on a full-thinking ReAct decision step (measured 1794) has
roughly 250 tokens of headroom.

## 3. Plan

Ordered by leverage. P1 alone fixes the reported output; P2 is what stops the
next model swap from doing this again.

### P1 — Detect truncation and retry with real headroom  *(the fix)*

In `_synthesize`, after `_complete`:

* Treat `finish_reason == "length"` with empty/whitespace visible content as
  **truncation, not refusal**, and re-issue **once** with
  `max_tokens = synthesis_retry_max_tokens` (new field, default **4096**,
  measured sufficient) and `low_effort=False` disabled only if the first
  attempt already ran low_effort and still overran.
* Return the retry's answer; if it also truncates, return `""` and let the
  caller's placeholder stand — but see P3 for what that placeholder says.
* Do not retry when content is non-empty: a long answer clipped at the end is
  still useful and re-rolling it would discard streamed tokens the user has.

Cost: one extra router call *only on the failing path*, which today produces
nothing at all. No egress change — same router, same endpoint (CLAUDE.md §2.1).

### P2 — Right-size the nano budgets  *(stop the cliff)*

* `synthesis_max_tokens` **1536 → 3072**. Above the measured 1794 worst case
  with a real margin, below the 4096 retry ceiling.
* `schedule_answer_max_tokens` **400 → 2048** (or drop `concise_schedule` on
  nano entirely — a 400-token cap only ever meant "short *answer*", and on a
  reasoning model it means "no answer").
* Search/thinking preset `max_tokens` **2048 → 3072**.
* Add a short comment at each site recording that these are *reasoning +
  content combined*, with the measured nano floor — the trap that made
  Super-tuned numbers silently unsafe.

### P3 — Make the failure legible when it does happen

* Extend `_REFUSAL_CUES` (or add an explicit placeholder check) so
  `_guard_refusal` recognises the synthesis placeholder and retries it like any
  other content-free answer.
* Replace the user-facing string on a *truncation* failure with an honest one:
  the current text blames the gathered information, which is wrong and
  misleading — the search worked; the answer step was cut off.
* Log `finish_reason` on the step record (counts/labels only — no prompt
  content, CLAUDE.md §2.4) so this is visible in telemetry next time instead of
  needing a live re-probe.

### P4 — Tests

* Backend: stub returning `finish_reason="length"` + empty content → assert one
  retry at the larger budget and a non-placeholder answer; assert **no** retry
  when `finish_reason="stop"`.
* Regression pin: `_is_refusal(placeholder)` is True.
* A budget-sanity test asserting every thinking-ON `max_tokens` in the config
  exceeds a documented nano reasoning floor, so the next model swap fails a test
  rather than a user's turn.

## 4. Explicitly out of scope

* Reverting to `nemotron3-super` — it is absent from the router catalog
  (404 `model_not_found`, 2026-09-01).
* Turning thinking off for synthesis: on nano, thinking-OFF puts the answer in
  `message.reasoning` with empty `content` (probed today), a different failure.
