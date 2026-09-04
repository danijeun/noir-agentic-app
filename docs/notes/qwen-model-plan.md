# Switching the demo to `qwen3.6-35b` — research + plan

> **STATUS: IMPLEMENTED 2026-09-01.** P0-P4 landed; 434 backend tests pass.
> Verified live on both models: streamed chars == final answer chars on every
> probe, Thinking panel populated, nemotron provably unregressed.
>
> **One correction to P0 as written below.** The plan said to keep the demux
> "unconditional, not model-gated". That was WRONG and the implementation does
> not do it. Nemotron with thinking ON emits NO `</think>` in content, so an
> unconditional splitter would treat its entire answer as pre-tag reasoning and
> post the whole thing to the Thinking panel. The choice cannot be made
> mid-stream either: qwen's first content delta is ordinary prose,
> indistinguishable from a nemotron answer's. So the demux is gated on
> `ModelProfile.inline_reasoning` (P1), with the safe value as the default for
> unknown models — which is why P1 had to land first, not second.

All findings below are **measured live** against `api.oppyai.com` on 2026-09-01,
not read from documentation.

## 1. What the router actually offers

`GET /v1/models` returns exactly two models:

| id | display_order | generation defaults |
|---|---|---|
| `nemotron3-nano` | 20 | max_tokens 65536, temp 1.0, top_p 0.95 |
| **`qwen3.6-35b`** | 30 | max_tokens 65535, temp 1.0, top_p 0.95, **top_k 20, presence_penalty 1.5** |

So "the qwen one" is **`qwen3.6-35b`**. Note it advertises a `presence_penalty`
of 1.5 in its defaults, which we currently never send — see P1.

## 2. The blocker: qwen streams its reasoning as the ANSWER

This is the finding that makes the switch a code change rather than a config
change.

**Nemotron** returns the reasoning trace in a **separate `message.reasoning`
field**, leaving `content` clean. **qwen does not.** It emits the reasoning
inline in `content`, as bare prose terminated by a **closing `</think>` with no
opening tag** (the chat template consumes the opener):

```
Here's a thinking process:
1.  **Analyze User Input:** ...
5.  **Output Generation:** Output: Two plus two equals four.
</think>

Two plus two equals four.
```

`message.reasoning` is empty on every qwen call. Measured on a streamed
synthesis: **2435 content frames, 0 reasoning frames**, 8715 chars of which
7815 were reasoning and 892 the answer.

**Non-streaming this is already handled.** `parser.split_thinking()` has an
explicit branch for a `</think>` with no opener (`parser.py:110-113`), built for
an earlier router quirk. Verified against qwen's real output: reasoning is
routed to the trace, `Two plus two equals four.` is the visible answer.

**Streaming is broken.** `_delta_text` forwards `delta.content` to `on_token`
whenever thinking is ON, and `on_reasoning` is fed from `delta.reasoning`, which
qwen never populates. A full live episode (`NOIR_MODEL=qwen3.6-35b`, real
search, real UI sinks) measured:

```
STREAMED to UI: 4817 chars      <- what the user watches type out
FINAL answer:    790 chars      <- what replaces it at `final`
REASONING sink:    0 chars      <- the Thinking panel stays EMPTY
```

The user would watch ~4000 characters of raw chain of thought — *"The user is
asking for the current value of the Japanese yen. From the search summary..."* —
stream out as if it were the answer, then get replaced wholesale. The Thinking
panel, meanwhile, shows nothing. **This must be fixed before the switch, not
after.**

## 3. Other measured differences

**`low_effort` is a no-op on qwen.** 171 vs 175 completion tokens on the same
prompt with and without it. The `fast_react_steps` and `low_effort_decision`
latency levers simply stop having an effect — they do no harm, they just stop
paying.

**Reasoning is far more expensive than nano's.** Same synthesis call:

| model | completion tokens | wall time |
|---|---|---|
| nemotron3-nano (low_effort) | 1144 | ~28 s |
| nemotron3-nano (full) | 1794 | ~31 s |
| **qwen3.6-35b (thinking ON)** | **2301 - 2900** | **54 - 64 s** |
| **qwen3.6-35b (thinking OFF)** | **250** | **5.9 s** |

Today's `synthesis_max_tokens = 3072` was sized for nano's 1794 floor. qwen's
thinking-ON synthesis reached 2900 — inside the same danger band that produced
the empty-answer bug this morning (`docs/synthesis-truncation-plan.md`). The
truncation retry added today would catch it, but it should not have to.

**Thinking OFF is the headline.** On the post-search synthesis the two answers
are of equal quality — both correct, both cited:

* ON  (53.6 s): *"As of September 1, 2026, the Japanese Yen trades at approximately 159.7460 yen per US dollar..."*
* OFF ( 5.9 s): *"As of September 1, 2026, the value of the Japanese Yen is defined by a USD/JPY exchange rate of 159.7460 (per reuters.com and tradingeconomics.com)..."*

**9x faster for the same answer.** That makes sense: post-search synthesis is
fact-fusion over an already-extracted quarantine summary, which is exactly the
mechanical work reasoning does not help with.

**Streaming is bursty, same as nano.** Inter-burst gaps of 1.83-2.03 s, median
intra-burst gap 0.1 ms. The rate-paced renderer shipped today
(`docs/answer-batching-plan.md`) applies unchanged and is, if anything, more
necessary here.

**Native tool calling is still unavailable.** `tool_choice="auto"` now fails
with **HTTP 400** *"split auto tool calling requires edge decoder
tool_call_parser support"* (nano returned 502 for the same defect). With
`tool_choice="none"` the model emits raw `<tool_call><function=web_search>`
markup in content rather than structured `tool_calls`. We already run the
prompted-parse path (`native_tools` OFF), and it works on qwen — the live
episode parsed its search call on step 1 with zero parse retries. **No change
needed**, and no reason to revisit `native_tools`.

## 4. Plan

### P0 — Stream-time think demux  *(the blocker; must land first)*

In `model_client/client.py`, split the content stream at `</think>` while it is
being received, mirroring what `split_thinking` already does after the fact:

* Until a `</think>` has been seen, content deltas go to **`on_reasoning`**.
* After it, they go to **`on_token`**.
* **Buffer across delta boundaries.** `</think>` is 8 characters and the stream
  delivers 1-3 chars per frame, so the tag will routinely arrive split
  (`</thi` + `nk>`). Hold back any trailing partial-tag prefix rather than
  emitting it and re-anchoring later.
* **Keep it unconditional, not model-gated.** Nemotron never puts `</think>` in
  `content` (it uses the separate field), so the demux is a no-op there. One
  code path, both models, and no model-name checks to go stale the next time the
  catalog moves — it has already moved twice
  (`[[noir-router-model-catalog-unstable]]`).

This also **fixes the empty Thinking panel for free**: the reasoning is now
delivered to the sink that feeds it.

### P1 — Per-model profile instead of one global tuning

Every budget and sampling constant in the repo is currently tuned for whichever
model happens to be deployed, which is how both of today's bugs happened. Add a
small profile keyed by model id in `router_cfg/`:

* `reasoning_floor_tokens` — the measured completion floor (nano 1794, qwen 2900).
* `synthesis_thinking` — whether the synthesis stage runs with thinking at all.
* `sampling` — including qwen's advertised `presence_penalty: 1.5` and
  `top_k: 20`, which we currently drop on the floor. qwen3-family models are
  documented as repetition-prone without it; worth an A/B before enabling.
* Unknown model id -> the most conservative profile, never a crash.

### P2 — Run the post-search synthesis with thinking OFF on qwen

The 9x measurement in §3 is the single largest win available here. Gate it on
the P1 profile (`synthesis_thinking: false` for qwen, unchanged for nano), and
A/B it on the benchmark suite (`eval/benchmark.py`, 25 cases) before making it
the default — one query is an anecdote, not evidence.

If it holds, a qwen search turn is *faster* than nano's despite qwen being the
larger model, because the expensive stage is the one being skipped.

### P3 — Budgets

* Raise `synthesis_max_tokens` to **4096** and `synthesis_retry_max_tokens` to
  **6144** so qwen's thinking-ON path clears its 2900-token floor with margin.
  (Moot if P2 lands, but P2 must not be the only thing standing between us and a
  blank answer.)
* Update `test_every_thinking_on_budget_clears_the_measured_reasoning_floor` to
  take the floor from the P1 profile rather than the hard-coded nano constant,
  so it protects whichever model is configured.

### P4 — Tests

* Demux unit tests over recorded qwen frames: reasoning before `</think>` never
  reaches `on_token`; the answer after it arrives complete and in order; a tag
  split across every one of its 8 possible boundaries still works; text
  containing no `</think>` at all (nemotron, thinking OFF) passes through
  untouched.
* An episode-level regression asserting **streamed chars == final answer chars**
  for a qwen-shaped stream. That single assertion is what would have caught the
  4817-vs-790 defect.
* Per-model budget-floor test (P3).

### P5 — Rollout

1. Land P0 + P4 first, verified against nano — the demux must be provably inert
   there before it becomes load-bearing for qwen.
2. Flip `NOIR_MODEL=qwen3.6-35b` locally; run the benchmark suite; compare
   answer quality and latency against the nano baseline.
3. Deploy with the model still on nano, confirm no regression, then flip the env
   var on the box — the two changes stay separable so a rollback is one env edit,
   not a redeploy.

## 5. Recommendation

Worth doing, and the switch is genuinely attractive — but **not as a one-line
env change**. `NOIR_MODEL=qwen3.6-35b` today would ship a demo that streams its
own chain of thought at the user with an empty Thinking panel. P0 is
mandatory; P2 is where the payoff is.

Honest trade-off: with thinking ON, qwen is roughly **2x slower** than nano for
the same work. The switch only clearly wins if P2 holds up on the benchmark.
