# Markdown generation & final-output — deep test plan

Date: 2026-07-14. Scope: everything between "the model emits text" and "the user
sees rendered Markdown", for all answer paths.

## 1. Where Markdown lives in the pipeline (research)

The answer text travels through five stages, each of which can corrupt it:

1. **Generation** — the prompts (`loop/prompts.py`) explicitly instruct the model
   to answer in Markdown (tables, lists, fenced code, LaTeX `$..$`/`$$..$$`).
   Three prompt protocols produce answers:
   - prompted-parse ReAct (`SYSTEM_PROMPT`, `ANSWER:` marker),
   - chat (`CHAT_SYSTEM_PROMPT`, `ANSWER:` marker),
   - synthesis / native / converse (no marker — whole visible text is the answer).
2. **Parsing** (`loop/parser.py`) — `split_thinking` strips think-blocks;
   `_extract_answer` finds the (possibly Markdown-decorated) `ANSWER:` marker and
   returns everything after it; tool steps instead extract a fenced ```json block
   or first balanced `{…}`. Risks: Markdown bodies containing braces, `json`
   fences, or the literal string `ANSWER:` (e.g. in a code sample) interacting
   with the marker/tool heuristics; the multi-marker fallback truncating to one
   paragraph.
3. **Streaming** (`controller._answer_sink`) — re-derives the visible answer from
   the accumulated raw text on every delta and emits only the newly appended
   suffix. Risk: a *decorated* marker (`**ANSWER:**`) whose closing emphasis
   arrives in a later chunk makes the regex match grow — earlier emitted chars
   could be wrong or duplicated. Invariant to test: for ANY chunking,
   `concat(streamed tokens) == final parsed answer`.
4. **Bridge** (`api/server.py` `/api/chat` NDJSON) — `token` events must
   concatenate to the `final.answer` (the UI shows the tokens live and then
   replaces with the authoritative answer; a mismatch = visible content flash /
   wrong output while streaming). Known caveat: `Runner` enables
   `synthesize_answer=True` (polish of short tool answers), which can replace the
   answer AFTER tokens streamed (docs/streaming-plan.md).
5. **Rendering** (`web/src/components/assistant-ui/markdown-text.tsx`) —
   remark-gfm + remark-math + rehype-katex, with a custom `preprocess`
   (`normalizeMathDelimiters`) that (a) rewrites `\(..\)`/`\[..\]` → `$..$`/
   `$$..$$` outside code spans, (b) escapes `#`/`%` and normalizes Unicode
   hyphens inside math, (c) maps unmatched delimiters while streaming. This is
   pure string logic and previously had ZERO tests (it lived un-exported inside
   the component).

## 2. Test matrix (plan)

| Layer | Suite | What it proves |
|---|---|---|
| Parser | `tests/test_markdown_output.py::TestParserMarkdownFidelity` | Markdown-rich answer bodies (tables, fenced code incl. ```json fences, nested lists, LaTeX, blockquotes, HTML-ish text) survive `parse_action` **byte-for-byte**, for every marker decoration |
| Parser edge | same file | literal `ANSWER:` inside the body / multi-marker degenerate case; tool-JSON examples inside an answer body do NOT become tool calls |
| Streaming | `TestStreamingFidelity` | for chunk sizes 1–13 over a markdown corpus (incl. decorated markers, think-blocks, math), concatenated `on_token` output == final answer, no duplication/garbage; converse + synthesis paths too |
| Loop e2e | `TestLoopMarkdownEndToEnd` | full `LoopController.run` over stub scripts: tool step → markdown answer; forced synthesis keeps markdown; `EpisodeResult.answer` fidelity |
| Bridge | `TestBridgeNdjson` | FastAPI `/api/chat` with a scripted stub runner: NDJSON well-formed (one JSON object per line), `concat(token) == final.answer`, persisted turn == answer |
| Frontend | `web/tests/markdown-math.test.mjs` (node:test, extracted `web/src/lib/markdown-math.ts`) | delimiter normalization, code-span protection, `#`/`%` escaping, Unicode-hyphen fix, streaming partials, idempotence on `$`-form input |
| Browser | project `verify` skill (stub backend) | rendered DOM: headings/table/code/KaTeX actually render in the SPA |

## 3. Refactor required

`normalizeMathDelimiters`/`escapeMathSpecials` extracted verbatim from
`markdown-text.tsx` into `web/src/lib/markdown-math.ts` (pure module, no React)
so they are importable by tests; the component now imports them. No behavior
change.

## 4. Findings (2026-07-14 — all fixed, all suites green)

Three real Markdown-corruption bugs found in `loop/parser.py` (`_ANSWER_RE` /
`_extract_answer`), all now fixed and regression-tested:

1. **Marker regex ate the answer's opening emphasis.** The unconditional
   optional closing-emphasis group after the colon consumed the `**`/`_`/`*`
   of an answer that legitimately STARTS with emphasis:
   `ANSWER: **Paris** is …` → `Paris** is …` (broken markdown reaches the UI
   on every such answer, streamed and final). Fix: the closing emphasis is a
   backreference to the opening decoration — only stripped when it mirrors an
   opener (`**ANSWER:**`); a bare `[*_]{1,2}` is only stripped when followed by
   whitespace/end (can never open a CommonMark emphasis span, and keeps the
   streaming sink from emitting a half-arrived `**` closer).
2. **`**ANSWER**:` (colon outside the bold) was rejected** → a good answer went
   into the reparse/continue spin. Fix: optional mirrored emphasis is accepted
   between `ANSWER` and the colon too.
3. **`ANSWER:` quoted inside a fenced code block was treated as a marker.** An
   answer explaining the protocol (marker in a code sample) triggered the
   multi-marker degenerate-case handling, truncating the real answer to one
   wrong paragraph. Fix: marker matches inside ``` fences / inline code spans
   are masked out before extraction.

Verified clean (no defect found): parser byte-fidelity for tables / fenced code
/ ```json samples / math / lists / GFM across all marker decorations;
streaming-sink invariant `concat(deltas) == final answer` for chunk sizes 1–13
on all paths (chat, tool→answer, stream_answer_after_search synthesis,
converse); bridge NDJSON well-formedness + token/final/persisted-turn
equality; frontend math preprocessor (15 node tests incl. code protection,
`#`/`%` escaping, streaming partials, prefix stability); browser render of
bold/italic/code/KaTeX with no raw markers leaked (Playwright + stub backend).

Suites: `tests/test_markdown_output.py` (96 tests; full backend suite 318
passing), `web/tests/markdown-math.test.mjs` (`cd web && npm test`).
