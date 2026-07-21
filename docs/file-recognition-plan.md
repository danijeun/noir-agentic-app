# Why uploaded files are "not recognized" — research + fix plan (2026-07-15)

> **Status: ALL PHASES (P0–P4) IMPLEMENTED and verified 2026-07-15.**
> Unit tests in tests/test_documents.py + tests/test_file_store.py (329 backend
> + 15 web green). Live verification: stub-bridge API runs (generic query,
> pleasantry-with-file → auto, project file, image-only upload, anaphoric
> follow-up ranked via history) + Playwright UI run (single drag-drop adds
> exactly one file, file bound to the user turn before the chat POST, amber
> unreadable warning renders). P4 findings: assistant-ui's composer core
> (@assistant-ui/core v0.14.x, base-composer-runtime-core.js) awaits ALL
> attachment adapter send()s before dispatching onNew — no upload/chat race
> exists (documented in web/src/runtime.tsx); the nested-dropzone double-add
> had already been fixed (thread.tsx non-nesting rule) and was re-verified live.

## Symptom

A file uploaded to a project or to a chat is visibly ingested (chip renders,
`/api/.../files` lists it), but the model answers as if no file exists
("I don't see any attached file"), or answers ignoring it.

## How a file is *supposed* to reach the model

```
upload (SPA) ──> POST /api/{projects|conversations}/<id>/files
             ──> EncryptedFileStore.add: extract → chunk → encrypt → index
chat turn    ──> POST /api/chat → space.doc_source(conv_id, project_id)
             ──> LoopController.run → _retrieve_documents(task, documents)
                   = BM25(+PRF) top-k over ALL chunks of project+conv files
             ──> if chunks: ctx.append(DOCUMENT_CONTEXT_FRAME)   ← the ONLY path
             ──> model sees excerpts as trusted prompt context
```

The model is never told a file exists **except** through retrieved excerpts.
That single fact explains almost every failure below.

## Root causes (ranked, with evidence)

### A. PRIMARY — zero-recall BM25 on generic/meta queries → doc context silently omitted
`rank.py::BM25Index.rank` drops zero-score chunks ("an unrelated upload
contributes nothing"). Generic doc queries share no content terms with the
document, so **every** chunk scores 0, `_retrieve_documents` returns `[]`,
`controller.run` appends **no** `DOCUMENT_CONTEXT_FRAME`, and the model has no
idea a file was uploaded. PRF expansion can't save it — it needs ≥1 positive
hit to mine terms from.

Reproduced live (chunked sample report):

| query | chunks retrieved |
|---|---|
| "summarize this file" | **0** |
| "what is this document about?" | **0** |
| "que dice el archivo?" | **0** |
| "summarize the attached report" | 1 |
| "what were the revenue numbers?" | 1 |

Exactly the queries a user types right after uploading. Non-English queries
against an English doc are near-guaranteed zero recall (no term overlap at all).

### B. The model gets no file manifest — zero retrieval ⇒ total invisibility
Nothing in the system prompt or context ever lists the uploaded files
(names/types/notes). So when A happens the model doesn't degrade — it flatly
denies the file exists. Also breaks "what files did I upload?" even when
retrieval works.

### C. `converse` mode bypasses documents entirely
`LoopController._converse` takes no `documents` and builds its own context.
`ModeRouter.classify` routes short turns (≤80 chars) through an LLM chitchat
check with **no knowledge that files are attached**. "here, look at this" /
"mira este archivo" style turns with an upload can land in converse and the
file is structurally unreachable that turn.

### D. Unextractable files fail silently (images, scanned PDFs, exotic docs)
`extract()` returns `text=""` + a `note` for images / scanned PDFs / parse
failures → `chunks=[]` → nothing ever retrievable. The `note` is stored in
`StoredFile` but is surfaced **neither to the model nor prominently to the
user**. The chip renders normally, so the user reasonably believes the file
"was uploaded" — and the model never sees it. (An `.xlsx`/`.pptx` falls into
"read as plain text" → mojibake chunks: present but useless.)

### E. Retrieval query is the current turn only
Follow-ups ("and section 3?", "expand on that") re-run retrieval on the bare
task text; anaphora ⇒ weak/zero term overlap ⇒ same as A on turns 2+ even when
turn 1 worked.

### F. To verify — frontend races (secondary)
- Composer attach: `AttachmentAdapter.send()` uploads then pushes into
  `pendingFilesRef`; `runTask` drains it. If assistant-ui ever dispatches
  `onNew` before all adapter `send()`s resolve, the chat POST races the upload
  and retrieval sees an empty store for that turn. Needs an ordering test.
- Drag-and-drop (2026-07-14) had a known nested-dropzone double-add; harmless
  for recognition but worth closing while in here.

### G. Silent decrypt-skip on key rotation
`EncryptedFileStore._load` skips undecryptable blobs with a bare `continue`.
After a `NOIR_CONV_KEY` change (e.g. `.env` lost in Docker restart —
known footgun), previously uploaded files vanish without any warning.

## Fix plan

### P0 — make files structurally visible (kills A + B; ~small, backend-only)
1. **File manifest, always.** In `controller.run`, when
   `documents is not None and len(documents.documents) > 0`, append a compact
   manifest block *before* any excerpts: name, content-type, n_chars, note
   ("report.pdf — PDF, 3 pages", "photo.png — image, no text extracted").
   New `FILE_MANIFEST_FRAME` in `prompts.py`. Requires `StoredFileMeta` to
   carry `note`/`n_chars` (check; add if missing) and `CompositeDocumentSource`
   already exposes `.documents`.
2. **Empty-retrieval fallback.** In `_retrieve_documents`: if BM25 returns 0
   hits but the store has chunks, fall back to the **leading chunks of each
   file** (round-robin, up to `doc_chunks_k`) — leading content is the right
   material for "summarize/what is this" anyway. Never return empty when
   chunks exist.
3. **Small-corpus full include.** If the corpus's total chunk chars fit a
   budget (e.g. ≤ 24K chars ≈ 6K tokens, config `doc_full_include_chars`),
   skip ranking and include **all** chunks in order. With a 128K context
   budget, retrieval on a 2-page file is pure downside.
4. Tests: generic-query retrieval non-empty; manifest present with files and
   absent without; small-file full include; large-file still top-k.

### P1 — mode routing must respect attachments (kills C)
1. Thread a `has_documents` signal into `Runner.run_episode` (it already gets
   `documents`; compute `len(documents) > 0` or `bool(documents.documents)`).
2. If documents exist (or `req.file_ids` non-empty this turn): never route to
   `converse` — force `auto`; also skip the LLM chitchat check (saves a call).
3. Test: short turn + non-empty store routes to auto and receives doc context.

### P2 — stop failing silently (kills D + G)
1. Upload response already returns metas — surface `note` + `n_chars==0` in
   the UI: chip badge / toast "No text could be extracted (scanned PDF —
   OCR not enabled)". Files with 0 chunks stay listed but visibly flagged.
2. Manifest (P0.1) already tells the *model* about note-only files, so it can
   say "I can see photo.png but it's an image with no extractable text"
   instead of denying the file.
3. `_load`: count decrypt failures and log a WARNING with the count; expose
   `unreadable: n` in `_files_payload` so the UI can hint at key rotation.
4. Optional: proper `.xlsx`/`.pptx` extractors (openpyxl/python-pptx, local,
   no egress) or at least a "unsupported format" note instead of mojibake.

### P3 — retrieval quality for follow-ups (kills E)
1. Condense the retrieval query with recent history (host-local, cheap): e.g.
   concatenate the last user turn(s) with the current task for BM25, or reuse
   the existing history-aware condense used by the search consent path.
   No new router call needed for the BM25 case.
2. Test: turn-2 pronoun query still retrieves.

### P4 — verify the frontend paths (F)
1. Ordering: instrument or read assistant-ui's composer send path; assert the
   chat POST fires only after all attachment `send()`s resolve. If not
   guaranteed, gate `runTask` on a pending-uploads promise.
2. Fix the nested-dropzone double-add.
3. Live verify with the `noir-agentic-demo:verify` skill: upload → "summarize
   this file" (worst-case query) in (a) a plain chat, (b) a project chat with
   a project file, (c) an image upload → model acknowledges it can't read it.

## Non-goals / privacy
All fixes are host-local (prompt assembly, ranking fallbacks, UI surfacing).
No new egress; excerpts still reach the core only through the router
(CLAUDE.md §2). No embeddings service — BM25 fallbacks keep everything pure
Python.

## Effort/risk

| Phase | Size | Risk |
|---|---|---|
| P0 | S–M | low — additive prompt context; watch token budget on many files |
| P1 | S | low |
| P2 | S–M | low |
| P3 | S | low — BM25-only change |
| P4 | M | verify-first; adapter internals may vary by assistant-ui version |

P0+P1 alone should eliminate the reported symptom.
