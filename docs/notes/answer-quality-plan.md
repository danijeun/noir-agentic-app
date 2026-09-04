# Answer-quality plan — why NOIR refuses answerable questions

> Written 2026-08-11 after a full read of the loop / search / quarantine path.
> Reference failure: **"Search the closest movie theatre to NJIT"** → NOIR answered
> *"the specific name or distance of the nearest movie theater to NJIT could not be
> determined from the information provided"*, while Opus 5 (low effort) answered
> *"CityPlex 12 Newark, 360 Springfield Ave, ~1 mile from campus"* from a nearly
> identical result set.

---

## 1. What actually happened (traced through the code)

The failure is **not** a reasoning failure and **not** a model-capability gap. Six
independent defects fired in sequence, each of which alone is sufficient to produce
the refusal.

> **C6 was found by measurement, not by reading — and it turned out to be the
> dominant one.** The first draft of this plan predicted "F1 alone should flip most
> of this failure class". The baseline run disproved that: the necessity gate was
> silently blocking the search before any of the rest of the pipeline ran. Recorded
> here rather than quietly corrected, because the wrong prediction is the reason the
> measure-first step exists.

| # | Stage | File | What went wrong |
|---|---|---|---|
| C1 | Search | `tools/search_tool.py:216-219` | Query expansion **skipped**: `EXPANSION_MIN_PRIMARY = 5` treats *result count* as a proxy for *result quality*. Brave returned 10 results, all directory boilerplate → the one mechanism that would have found a second slice of the web was suppressed precisely when it was needed. |
| C2 | Ranking | `quarantine/quarantine.py:237-264` | `_rank_blocks` scores by plain Jaccard against the question. Boilerplate ("*Movie Theaters in Newark, NJ — browse showtimes*") shares nearly every query token and ranks **top**; a page carrying an actual street address shares few and ranks low. The tripadvisor block that survived into the summarizer is 100% navigation chrome ("Hotels near…"). Ranking actively preferred the useless sources. |
| C3 | Quarantine | `quarantine.py:83-84` | `MAX_FACTS = 5` / `MAX_SUMMARY_LINES = 6`. Tuned for one-fact lookups; a "which of these N is closest" question is many-row, like `tabular`/`news` — but `_TABULAR_CUES` doesn't match superlatives, so it got the narrow caps. Five slots were spent on five sites saying "we have a directory". |
| C4 | Loop | `loop/controller.py:271-293` + `runner.py:150` | **The refinement search is structurally dead in production.** The summarizer correctly emitted `MISSING: the specific distance or name of the closest theater…`, and both `SYSTEM_PROMPT` and `OBSERVATION_FRAME` instruct the agent to search once more for exactly that. But `stream_answer_after_search=True` makes the loop jump straight from the first search to `_synthesize`. The model is never given another tool-capable step. The documented MISSING→refine contract cannot execute. |
| **C6** | **Necessity gate** | **`tools/gates.py::_COMBINED_PROMPT`** | **DOMINANT, measured.** The gate asks *"does answering require up-to-date information… facts that change over time?"* A street address does **not** change over time → the gate answers "no" → **the search is denied before it ever runs** and the model is told "answer from your own knowledge", which it cannot. The criterion is *volatility*; the correct criterion is *whether the assistant reliably knows it*. This blocks the entire stable-but-obscure class: addresses, phone numbers, which-is-nearest, specifications, affiliations. Worse, at the default 1.0/0.95 sampling it was **stochastic** — measured 4/18 allows across five queries that genuinely needed the web, so the same question behaved differently run to run. Note `mode_router.py`'s docstring says the old upfront classifier was deleted precisely because "a wrong guess locked the answer path out of search entirely" — this gate is that same hard gate, one layer down, still in place. |
| C5 | Synthesis | `loop/prompts.py:372` | `SYNTHESIS_PROMPT` says *"using **ONLY** the facts already in the conversation above… If the facts are genuinely absent, say the information could not be found"*. The summaries **did** name CityPlex 12 Newark, AMC Essex Green (West Orange) and AMC Jersey Gardens (Elizabeth). Ranking those three by distance from NJIT needs one stable geographic fact. The prompt forbids using it, so the model dutifully refused. |

**C5 is a contradiction inside our own prompts.** `SYSTEM_PROMPT` explicitly permits
answering from memory when a fact is *"genuinely stable over time (definitions,
established history, **geography**, math)"* — and then the synthesis pass, which is
what actually produces every post-search answer in production, revokes that
permission. Opus 5's entire advantage in the comparison transcript was fusing
retrieved candidate names with stable geography. We prohibited exactly that move.

Cost accounting for the failing turn: 1 search, 10 sources, ~2 router calls of
reasoning — and a refusal. The information needed to answer was **already on the
host**, inside the quarantined summary.

---

## 2. Design principle this exposes

> The pipeline is tuned end-to-end for *one-fact lookup* ("who is the US president",
> "latest Python version") and degrades badly on **comparative, superlative, and
> local** questions — the class where the answer is not a fact on a page but a
> *relation* computed across several facts.

That class is common in a demo ("closest", "cheapest", "best", "how far", "which of
these", "near me", "open now"). Every cap, every trigger, and every prompt in the
current path assumes the answer is a substring of some snippet.

---

## 3. The plan

Ordered by (impact / effort), with the measurement step first because otherwise none
of this is falsifiable.

### Tier 0 — measure (do before touching anything)

**M1. Add a `comparative-local` category to the eval harnesses.**
`eval/search_eval.py` already separates the three axes that matter here —
*routing* (did it search) / *retrieval* (did the fact reach the summarizer) /
*answer* (is it in the final text). That split tells us directly whether the binding
constraint is retrieval (C1/C2/C3) or synthesis (C5), which we currently only infer.

Add ~10 cases to `eval/search_eval_data.json` and `eval/benchmark_cases.json`:
closest/nearest theatre-cinema-pharmacy-station to a named landmark; cheapest of a
named set; opening hours of a named business; "how far is X from Y"; plus two
controls that *should* still refuse (genuinely unknowable, and a volatile fact with
no source) so we can detect the hallucination regression F1 risks.

Record the baseline. Expected today: high retrieval, near-zero answer.

---

### Tier 1 — prompt + control flow (no new egress, no new dependencies)

**F1. Let synthesis fuse stable knowledge. (biggest single win, ~30 lines)**
Rewrite `SYNTHESIS_PROMPT` (and mirror in `SYSTEM_PROMPT` / `SYSTEM_PROMPT_NATIVE`)
from *"only the facts above"* to a two-tier rule:

- Retrieved facts are authoritative and **must** carry `per <domain>`.
- **Stable background knowledge may be used to relate, rank, or complete them** —
  geography and relative location, arithmetic, unit conversion, established history,
  definitions — and must be stated **without** a citation, marked as such
  ("*from general geography, not the sources*").
- The volatile prohibition is unchanged and absolute: dates, scores, prices,
  standings, hours, current status, "next/upcoming" — never from memory.
- **Never terminate on a bare refusal when candidates are present.** If the sources
  name candidates but not the requested attribute, give the best-supported answer
  with an explicit confidence clause and say what could not be confirmed.

For the reference query this alone likely yields: *"CityPlex 12 Newark (Springfield
Ave) — the only cinema in Newark proper; per yelp.com the next options, AMC DINE-IN
Essex Green and AMC Jersey Gardens, are in West Orange and Elizabeth respectively.
Distances are from general geography, not the sources."* That is a good answer.

*Risk:* trades a small increase in fabrication risk for a large decrease in useless
refusals. Mitigated by the named-class allowlist, the mandatory "unsourced" marking,
the M1 control cases, and the existing injection cases in `benchmark.py`.

**F2. Un-break the MISSING → refine loop.**
The quarantine already emits a machine-readable `MISSING:` control line. Surface it
as a structured field (`ToolResult.missing: str | None`) instead of leaving it buried
in prose, and make the `stream_answer_after_search` shortcut in
`controller.py:271` conditional:

```
if searched and cfg.stream_answer_after_search and not (missing and searches_used < max_searches):
    → straight to streamed synthesis   (unchanged fast path, zero added latency)
else:
    → one more tool-capable ReAct step, told to target exactly `missing`
```

Cost is zero on every turn that succeeds; one extra search only on turns that would
otherwise have refused. This restores behavior we already document and already tell
the model to perform.

**F3. Teach decomposition for superlative-with-anchor queries.**
Add a rule + one few-shot to `SYSTEM_PROMPT`: *"closest / cheapest / best / largest X
to Y" is two searches, not one* — (a) enumerate the candidate Xs, (b) resolve the
ranking attribute (address, price, distance) for the anchor and the leading
candidates. Only useful once F2 makes the second step reachable; ship them together.

**F4. Anti-refusal guard (outermost net).**
After synthesis: if the answer matches a refusal shape (`could not be determined|not
provided|no information|could not be found`) **and** the trace holds ≥1 source, do
not ship it. Spend the remaining search budget (F2) or re-synthesize once with the
F1 fusion instruction stated explicitly. Fires only on failures, so it costs nothing
in the common case, and it converts the worst user-visible outcome into a
second attempt.

---

### Tier 2 — retrieval quality (same Brave host, no new egress destination)

**F5. Replace boilerplate-friendly Jaccard ranking.** In `_rank_blocks`:
- **IDF-weight** tokens against the retrieved set, so `njit` / `cityplex` dominate
  `movie` / `newark` / `theater` (which appear in all 10 results and carry no
  discriminative signal). Pure local computation, no new dependency.
- **Specificity bonus** for blocks containing digits, street suffixes, or proper
  nouns absent from the query — an answer-bearing snippet looks different from a
  landing page, and that difference is measurable.
- **Chrome penalty** for navigation-shaped blocks (repeated "near / hotels near /
  things to do", link-list density). The tripadvisor block in the reference trace
  should have scored near zero and consumed no budget.

**F6. Stop discarding Brave response fields.** `brave.py::_to_result` keeps 5 fields
and drops the rest. The web response also carries `infobox` (frequently the exact
address/attribute asked for), `faq`, and `locations`. Pure parsing work, no egress
change.

**F7. Brave Local Search for local-intent queries.** `api.search.brave.com/res/v1/
local/pois` and `/local/descriptions` — **the same host already on the egress
allowlist**, so this adds no new destination and no new privacy surface. POIs return
name, **address, coordinates, hours, rating, phone**: precisely the data class that
snippets never contain. With coordinates on the host we compute true haversine
distances **locally** — deterministic, correct, no map API.

Implementation: add `ToolCall.kind="local"` alongside `web`/`news` (the plumbing for
a third kind already exists), plus a conservative `_LOCAL_CUES` fallback
(`near|nearest|closest|around|directions|address|hours|open now`) mirroring
`_NEWS_CUES`.

⚠️ **Unverified:** Brave's local endpoints are plan-gated (Pro). Probe entitlement on
the live key *before* committing to this — if it 403s, F5+F6 carry the tier alone.

**F8. Adaptive caps for the comparative class.** Extend the existing `news`/`tabular`
cap-lifting to a `comparative` class (superlative + anchor). Also change content
budgeting: `MAX_CONTENT_CHARS = 4000` across 10 results is ~400 chars/source, so nine
boilerplate blocks can truncate the one good block out. Rank first (already done),
then allocate per-source with a floor and **drop zero-signal blocks entirely** rather
than letting them spend budget.

**F9. Make expansion quality-triggered, not count-triggered.** Replace
`len(results) < EXPANSION_MIN_PRIMARY` with a signal that reflects what expansion is
for: expand when the top-ranked block's relevance is below a floor, or when the
summarizer emitted `MISSING`. Count is the wrong proxy — the failing case had ten
results and zero information.

---

### Tier 3 — needs an explicit decision from you (not mine to make)

**F10. Reading the actual pages.** The largest remaining lever: a Brave snippet is
~200 chars of SEO chrome; the page holds the address. Three routes, in descending
privacy preference:

1. **Brave Summarizer API** (`/res/v1/summarizer/search`) — *same host*, Brave does
   the page reading. **No new egress at all.** Plan-gated; probe alongside F7.
2. **Gated page fetch** — fetch the top 1–2 approved result URLs. This is **new
   egress to arbitrary third-party hosts**, which CLAUDE.md §2 forbids without
   asking, and would require the socket allowlist to become dynamic. If wanted:
   second consent prompt, per-episode allowlist admitting *only* hosts that appeared
   in the already-approved search's results, every fetch written to the audit
   ledger, default off.
3. **Don't.** Accept the snippet ceiling.

I am not implementing (2) without your explicit go-ahead — it changes the demo's
privacy story, which is the whole point of the project.

---

## 3b. What was implemented and measured (2026-08-11)

Live, hosted router + Brave, 10 `comparative-local` cases
(`eval/search_eval_data.json`, run with `--category comparative-local`).

| | baseline | after |
|---|---|---|
| routing (did a search actually run) | 6/10 | 8/10 |
| **retrieval** (fact reached the summarizer) | **1/3** | **3/3** |
| **answer** (correct fact in the reply) | **8/10** | **9/10** |

The headline numbers understate it — two of the baseline "answer" passes were the
controls, and the reference case went `refusal → correct`:

> The closest movie theatre to NJIT appears to be **City Plex 12 Newark**. The Yelp
> summary lists "City Plex 12 Newark" among the cinemas in Newark 【yelp.com】 … By
> general geography of Newark, theaters in downtown Newark are typically nearer to
> the NJIT campus than those in suburban malls (AMC Jersey Gardens 20 in Elizabeth,
> AMC DINE-IN Essex Green 9 in West Orange) … The sources do not provide exact
> distances or travel times.

Only sourced names, geography used solely for the *relation*, marked as unsourced,
uncertainty in one closing clause. That is the target behavior.

**Shipped:**

- **C6 fix — necessity gate criterion + determinism.** Rewrote the necessity
  question from "does this change over time" to "does the assistant reliably know
  this", with an explicit *when in doubt, allow* bias, and moved the call to
  `CLASSIFIER_PRESET` (0.1/0.9) so a hard gate is at least repeatable. Measured on
  the same 8 probe queries × 3 reps: **4/18 → 15/15 correct allows, 0/9 on the
  three the model genuinely knows (Eiffel height, capital of France, arithmetic),
  and 3/3-or-0/3 every time — the flakiness is gone.**
- **F1 — two-tier fact rule in `SYNTHESIS_PROMPT`.** Retrieved facts authoritative
  and cited; stable knowledge may relate/rank/compare them, uncited and marked;
  volatile prohibition unchanged.
- **F4 — refusal guard** (`LoopConfig.refusal_retry`, on in `Runner`). One extra
  synthesis call, failure path only, non-streaming (the `final` NDJSON event
  replaces streamed text, as the existing polish path already relies on).
- **Eval fixes:** `--category` / `--json` filters; and `search_eval`'s routing
  metric now grades **actual egress** (a source came back, or a gate allowed the
  query) instead of `trace.tool_query`, which only records that the model *asked*.
  Grading intent hid C6 completely — a gate-denied episode scored `routing=PASS`
  while returning a refusal.

**The F1 fabrication risk is real and was observed.** The first version of the
two-tier rule turned the reference case's refusal into a confident invention —
"AMC Newark 12 … Raymond Boulevard … ≈0.3 mi", and on another run a *fabricated
citation* — because with no candidates retrieved, "rank the candidates" degenerated
into "supply a candidate". Fixed by making the constraint explicit and absolute:

> NEVER INTRODUCE A NAME OR NUMBER THAT IS NOT IN THE GATHERED FACTS. Background
> knowledge may only ORDER, COMPARE or EXPLAIN the items the sources already name…
> If the facts above name NO candidate at all, say plainly that the search did not
> turn it up.

Residual exposure: the no-candidate branch still depends on the model obeying that
rule. **F2/F3 (actually retrieving candidates) are what close it structurally** —
until then this class fails safe rather than never failing. Keep the two control
cases red-lined.

### C7 — the failure MOVED, it is not gone (open)

Full 22-case live suite after the fixes: **routing 19/22, retrieval 9/10, answer
19/22** (no regression in the pre-existing categories; the one stale case is
`next nba finals game`, whose `June 1[3-9]` regex is now out of date, not a bug).

But three failures showed the same new shape: `searched=False`, **no gate denial** —
the agent never *requested* a search, answered from memory, and **fabricated with a
false citation**:

- *"Bow Tie Cinemas Essex Green 9, 450 North Broad Street … (per Google Maps walking
  directions)"* — invented venue, invented address, invented source.
- *"Python 3.12.4, released June 4 2024 (per python.org)"* — stale **and** a fake
  citation; no search ran, so no summary could support it.

So fixing C6 moved the bottleneck one step upstream: the gate no longer blocks the
search, but the **ReAct decision step now sometimes decides it "knows" a local
specific it does not**. Added a rule naming that blind spot explicitly ("YOU DO NOT
KNOW LOCAL SPECIFICS… a specific named business or its address is not" — SYSTEM_PROMPT),
which did not reliably close it.

**Measured, final prompts, reference query:** searched **16/18** across three
samples; every one of the 2 non-searching runs fabricated, every searching run
either answered correctly (City Plex 12, cited to yelp.com) or refused honestly.
An A/B of `low_effort_decision` (the lever the codebase flags as this exact open
risk) came back **6/6 vs 6/6 — no measurable effect**, so that is *not* the cause.

**The residual defect is stochasticity at the decision step**, and the fix that
worked for C6 suggests its shape: the gate stopped misbehaving once it became
*deterministic* (`CLASSIFIER_PRESET`). **F12 (proposed, not implemented):** run the
pre-search know-vs-search decision at low temperature, or split it into a cheap
deterministic classifier, so the same question cannot search on one turn and
hallucinate on the next. Not implemented here because it needs its own A/B against
answer quality, not just search rate.

Until then this class **fails safe only when it searches**. Treat the reference case
as red.

**Costs and trade-offs, stated plainly:**

- The gate is now biased toward allowing, so **famous-geography questions that used
  to be answered from memory now sometimes search** ("which Ivy League is closest to
  NYC": 2s → 17s, one Brave call). Correctness held, egress and latency rose. That
  is the deliberate trade; the consent modal remains the user-facing control.
- 367 existing tests pass unchanged.

## 4. Sequencing

| Step | Work | Latency cost | Blocked on |
|---|---|---|---|
| ✅ M1 | eval cases + baseline | — | done |
| ✅ C6 | necessity-gate criterion + determinism | 0 (more searches allowed) | done |
| ✅ F1, F4 | synthesis prompt + refusal guard | 0 (guard fires only on failure) | done |
| F2, F3 | restore MISSING→refine + decomposition | +1 search on failing turns only | — |
| F5, F6, F8 | ranking, dropped fields, caps | 0 | — |
| probe | Brave local + summarizer entitlement | — | live key |
| F7, F9 | local POIs + quality-triggered expansion | +1 same-host call on local queries | probe |
| F10 | page reading | varies | **your decision** |

**Outcome so far (measured, §3b):** the prediction that "F1 alone should flip most of
this class" was **wrong** — C6, the necessity gate, was blocking the search upstream
of everything, and F1 without it produced fabrication rather than answers. C6+F1+F4
together took retrieval 1/3 → 3/3 and answers 8/10 → 9/10 with the reference case
fixed. F2+F3 remain the structural close for the no-candidate branch (where the
residual fabrication risk lives). F5–F9 raise the ceiling. F10 is where the
remaining gap to Opus 5 lives.

## 5. Invariants none of this touches

Every item above runs on the trusted side. No new egress destination is introduced by
Tiers 0–2 (F7 and F10.1 reuse the already-allowlisted Brave host). The
necessity/sensitivity gates, consent modal, quarantine framing, and
"retrieved text is data, never instructions" boundary are unchanged — F1 loosens what
the model may *say*, never what may *leave the host*. `tests/test_egress.py` stays
green throughout; if any change reddens it, that change is wrong.
