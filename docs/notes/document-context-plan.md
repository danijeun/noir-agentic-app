# Document-context relevance plan

**Problem (diagnosed 2026-08-11):** when a conversation has any file attached,
the agent sometimes answers an unrelated question by explaining the most
recently attached document instead. Not hallucination — every step is
deterministic, and there is an explicit instruction telling it to do this.

## Root cause chain

| # | Where | What it does |
|---|---|---|
| 1 | `api/server.py:833` | Retrieval pool = the WHOLE conversation file store + all project files, on every turn, forever. `req.file_ids` (which files the user attached to THIS turn) is used only to draw chips on the user bubble — it never reaches retrieval. |
| 2 | `loop/controller.py:661` | **Full-include bypass**: corpus ≤ `doc_full_include_chars` (24,000 chars ≈ most real uploads) skips BM25 entirely and injects every chunk verbatim, unranked, score 0. |
| 3 | `loop/controller.py:670` | `_lead_chunks` fallback: BM25 returning nothing (the unrelated-question case) injects each file's opening chunks anyway. Zero relevance is treated as a retrieval bug, never as a signal. |
| 4 | `loop/controller.py:707` | `_ensure_doc_coverage` reserves one slot per file, falling back to its lead chunk at score 0. With `CONVERSATION_BOOST = 1.25` (`composite.py:18`) the newest conversation file is structurally guaranteed a slot. |
| 5 | `loop/prompts.py:336` | `DOCUMENT_CONTEXT_FRAME` is a document-EXPLANATION template ("treat these as authoritative", "write a THOROUGH answer", "use every relevant fact"), injected unconditionally. Its only hedge covers *missing* facts, never *irrelevant* ones. |
| 6 | `loop/controller.py:244-248` | Doc block is appended as a **user-role** message after all history and immediately before the question — maximum recency salience, reads as something the user just said. Rebuilt fresh each turn, never stored in history, so it looks newly handed over every time. |
| 7 | `loop/context.py:48-53` | Trimming drops **oldest** turns first. The doc block is appended last, so real conversation history is evicted before the document — the opposite of what the user wants. |

`documents/store.py:39` / `rank.py:156` already do the right thing (BM25 drops
zero-score chunks). Items 2–4 defeat that guarantee at the controller layer.

**Why it was built this way:** every one of items 2–5 is a fix for the *opposite*
failure (`noir-multifile-only-first-seen`, `noir-file-recognition-bug`,
`noir-doc-answer-detail`). None shipped with a counterweight, and all 22 tests in
`tests/test_documents.py` assert documents *reach* the prompt. This is that
tuning overshooting.

## Design: per-turn document salience

Three levels, computed locally per turn (no extra router call):

- **foreground** — the user attached files to THIS turn (`file_ids` non-empty).
  Those files are what the turn is about. Current behavior is correct here:
  guaranteed inclusion, thorough frame, placed adjacent to the question.
- **directed** — nothing attached this turn, but the question is about the
  documents: a deictic reference ("this file", "the document", "summarize",
  "el archivo", "resume esto") **or** genuine BM25 relevance above a floor.
  Same treatment as foreground.
- **background** — neither. Files exist but this question is not about them.
  Manifest only (so the model still knows they exist and never denies them);
  excerpts only if they genuinely score; neutral frame with an explicit
  ignore-if-irrelevant clause; no full-include, no lead-chunk fallback, no
  per-doc coverage floor; placed *before* history so it is trimmed first.

Every earlier fix is preserved in the case it was built for, and removed only in
the case where it misfires.

## Phases

**Status: P1–P6 all implemented and green (367 tests passing, 2026-08-11).**
Not yet verified live against the router + UI.

- **P1 — plumb the turn's attachments.** DONE. `file_ids` → names, threaded
  `server.py` → `Runner.run_episode` → `LoopController.run`.
- **P2 — salience classifier.** DONE. `_doc_salience(task, documents, attached)`;
  local regex (EN/ES) + BM25 max-score floor. No router call.
- **P3 — gate the injection paths.** DONE. Full-include, `_lead_chunks`, and
  `_ensure_doc_coverage` fire only for foreground/directed.
- **P4 — split the frame.** DONE. Keep `DOCUMENT_CONTEXT_FRAME` for
  foreground/directed, add `DOCUMENT_CONTEXT_FRAME_BACKGROUND` (neutral, with
  the ignore clause). Add the ignore clause to both.
- **P5 — placement + trim order.** DONE. Background block goes before history
  (trimmed first); foreground/directed keeps its position adjacent to the
  question and is pinned so history-trimming cannot evict it. Requires
  `ContextWindow` to support more than one pinned message.
- **P6 — tests.** DONE. Negative cases across all three injection paths: unrelated
  question + attached document → no doc excerpts, no explanation of the doc.

## Non-goals

- No new egress, no new router call on the doc path (salience is local).
- No change to extraction, chunking, BM25, or the encrypted stores.
- Privacy boundary untouched: same chunks, same trusted-side prompt context.

## Built

| File | Change |
|---|---|
| `loop/prompts.py` | New `DOCUMENT_CONTEXT_FRAME_BACKGROUND` (neutral, explicit ignore clause). `DOCUMENT_CONTEXT_FRAME` gains an "answer what was asked, the documents are not a subject in their own right" clause. `FILE_MANIFEST_FRAME` gains "their presence does not mean the question is about them". |
| `loop/controller.py` | `_DOC_REFERENCE_CUES` (EN/ES deictic), `_ANAPHORIC_CUES` + `_ANAPHORIC_MAX_CHARS`, `DOC_DIRECTED_SCORE_FLOOR`, `LoopConfig.doc_salience_gating`, `_doc_salience()`; `run(attached_files=...)`; salience-gated `_retrieve_documents` and `_format_doc_context`; salience-based placement + pinning; converse-upgrade now keyed on salience. |
| `loop/context.py` | `_pinned` single slot → list. Pinning the doc block *and* the task silently dropped the first one. |
| `runner.py` | `run_episode(attached_files=...)`; the converse-classifier bypass is now keyed on files attached THIS turn, not on any file existing. |
| `api/server.py` | Passes `[m.name for m in attached]` into the episode — the `file_ids` signal it previously resolved for display chips and discarded. |
| `tests/test_documents.py` | 13 new cases: three background-turn negatives (one per injection path), the three directed routes, the frame/placement contracts, anaphora rescue + its bound, A/B toggle. One existing test rewritten (it encoded the overshoot). |
| `tests/test_doc_salience_bridge.py` | New. End-to-end over `/api/chat`: same unrelated question, with and without `file_ids`. |

## Verification still owed

Live run against the router + SPA (`Skill: noir-agentic-demo:verify`): upload a
file, ask three unrelated questions, confirm no document explanation; then ask
about the file and confirm the grounded answer is unchanged.
