# Plan — "Navigating the Interface" section with figures for the technical report

Status: proposal, not yet implemented.
Target document: `docs/technical-report.md` → `docs/technical-report.pdf`.

---

## 1. What exists today (researched, not assumed)

**The report.** `docs/technical-report.md`, 253 lines, 10 top-level sections
(Executive Summary → References), 14 PDF pages. It is a pandoc Markdown file with a
large YAML header that already configures the whole book: `documentclass: article`,
A4 with 2.5 cm margins, Latin Modern fonts, `toc-depth: 1`, `numbersections: true`,
`colorlinks` in MidnightBlue, a `fancyhdr` running head, `sectsty` sans headings,
`booktabs`, and a hand built title page via `titling`.

**Build pipeline.** The PDF's own metadata reports `Creator: LaTeX via pandoc`,
`Producer: xdvipdfmx` — so it is pandoc → XeLaTeX. Both are installed
(`/usr/bin/pandoc`, `/usr/bin/xelatex`). **There is no build script committed**; the
command lives only in shell history. This plan adds one so the figure build is
reproducible.

**Figures.** The report currently contains **zero images** (`grep '!\['` → no hits) and
there is no `docs/images/` directory. This section will be the first illustrated one,
so it also has to establish the figure conventions.

**The UI being documented.** React 19 + assistant-ui SPA in `web/`, built with Vite and
served same-origin by the FastAPI bridge:

```
(cd web && npm install && npm run build)
uvicorn noir_agentic_demo.api.server:app --host 127.0.0.1 --port 8000
```

Surface inventory taken from `web/src` (labels quoted verbatim from the code):

| Area | Source | User-visible affordances |
| --- | --- | --- |
| Auth | `components/auth/AuthScreen.tsx` | "Sign in", "Create an account", "Reset it", "Back to sign in", Google sign-in |
| Account | `components/auth/AccountDialog.tsx` | "Account", "Change password", "Delete account", "Sign out" |
| Sidebar | `components/ProjectsSidebar.tsx`, `assistant-ui/thread-list.tsx` | "Projects" accordions, "Chats" (unfiled), "New project", "Search chats", "Rename chat", "More options" |
| Composer | `assistant-ui/thread.tsx` | "Message input", "Send message", "Stop generating", "Add Attachment", voice input, **auto-search consent toggle** |
| Reasoning | `components/ThinkingPanel.tsx` | collapsed-by-default "Thinking" disclosure, streamed live |
| Transparency | `components/RunDetails.tsx` | "Privacy gate decisions" (allowed / **DENIED**, minimal query), "Attached-document excerpts used" |
| Consent | `components/ConsentDialog.tsx` | per-search human-in-the-loop egress prompt |
| Files | `components/FileManager.tsx`, `MessageFileChips.tsx`, `FilePreviewDialog.tsx` | drag-and-drop or click upload, inline file chips, "Preview" |
| Projects | `components/ProjectOverview.tsx` | "Project files", shared instructions |
| Backup | `components/BackupControls.tsx` | "Export current chat", "Import a chat backup" |
| Search | `components/ConversationSearchResults.tsx` | in-app conversation search |

**Accuracy trap found during research:** there is **no chat/thinking/search mode picker
in the composer.** `CLAUDE.md` §8 and older docs describe three modes, but the shipped
UI is the *self-deciding* agent — the only mode-adjacent control is the auto-search
consent toggle beside the "+" button. The section must document the UI as built, and a
sentence should reconcile the two so a reader holding the architecture chapter in mind
is not confused.

**Screenshot tooling.** `playwright` is **not** in the default python
(`/home/jeun/ml-env`) but **is** importable from `~/.venvs/noir-demo` (the project venv,
per `CLAUDE.md` §5), and Playwright's Chromium builds are already cached in
`~/.cache/ms-playwright` (chromium-1223/1228 + headless shell). So scripted, repeatable
capture is available with no new install and no new egress.

---

## 2. Design decisions

1. **Placement — new section 6, "Navigating the Interface"**, between *Prompt
   Architecture* (§5) and *Threat Model and Limitations* (§6, which becomes §7). The
   report currently walks the reader inward, from zones to components to prompts; the
   interface is the outermost layer and reads best after the mechanism is understood but
   before the caveats. Sections after it renumber automatically (`numbersections: true`).
2. **Narrative, not a manual.** The report's register is expository prose in full
   sentences. The section should read as a guided tour that repeatedly ties an
   affordance back to the privacy obligation (the consent dialog *is* the egress gate,
   the gate panel *is* the audit trail), not as a numbered click-path.
3. **Figures are captioned and referenced.** Pandoc turns `![Caption](path)` on its own
   paragraph into a floating LaTeX `figure` with `\caption`. Add
   `fig-cap-location: bottom` and — because floats in a 14-page report drift badly —
   `\usepackage{float}` plus `\floatplacement{figure}{H}` in `header-includes` so each
   figure lands where it is written.
4. **Screenshots are scripted, never hand-taken.** A committed Playwright script means
   the figures can be regenerated after any UI change instead of silently rotting.
5. **Privacy review of the images themselves.** This is a privacy report; a leaked
   personal email address or real conversation in a figure would be an embarrassing
   contradiction. Capture runs against a **seeded demo account** with a neutral
   identity, and every image gets eyeballed before commit.

---

## 3. Figure inventory (8 figures, deliberately capped)

Fourteen pages of prose can carry roughly this many before the document becomes a
slideshow. Each earns its place by showing something prose cannot.

| # | File | Shows | Why it earns a page |
| --- | --- | --- | --- |
| 1 | `ui-01-full-window.png` | Whole app: sidebar, thread, composer | The one orientation figure; every later figure is a crop of it |
| 2 | `ui-02-sidebar-projects.png` | Projects accordion expanded over the unfiled "Chats" list | The hierarchy is the hardest thing to convey in words |
| 3 | `ui-03-composer.png` | Composer close-up: input, "+", auto-search toggle, send/stop | Anchors the "no mode picker" correction |
| 4 | `ui-04-consent-dialog.png` | The per-search egress consent modal | **The keystone figure** — the privacy boundary made visible |
| 5 | `ui-05-thinking-panel.png` | "Thinking" disclosure expanded mid-run | Shows reasoning is surfaced, not hidden |
| 6 | `ui-06-run-details.png` | "Privacy gate decisions" with an allowed and a DENIED gate + minimal query | The audit trail; pair the capture with a query that trips a gate |
| 7 | `ui-07-files.png` | Upload chips on a turn + `FilePreviewDialog` open | Local grounding, host-local by construction |
| 8 | `ui-08-account-backup.png` | Account dialog + export/import controls | Encrypted persistence and data portability |

Optional ninth, only if the section feels thin: the auth screen. It is the least
interesting surface and is the first cut if page count grows.

---

## 4. Implementation steps

**Step 1 — capture harness.** Add `scripts/capture_ui.py`, run with
`~/.venvs/noir-demo/bin/python`. It should:

- launch the bridge on a scratch port with `NOIR_BACKEND=stub` and a temp
  `NOIR_CONV_KEY` / temp store dirs, so nothing touches real conversation data;
- open Chromium at a fixed **1440×900, `device_scale_factor=2`** (retina crispness at
  A4 print size), light theme pinned;
- seed a scripted session: create a project, upload a small fixture document, send a
  prompt that triggers search (for figures 4 and 6) and one that does not;
- capture each figure by **element selector** where possible (`locator.screenshot()`),
  falling back to a clipped viewport shot — element shots stay stable across window
  resizing;
- write PNGs to `docs/images/`, one file per figure, and print a manifest.

Sensible extras: `--only <n>` to re-shoot a single figure, and a `--headed` flag for
debugging.

**Step 2 — deterministic demo data.** A `scripts/fixtures/ui_demo/` folder with a small
neutral PDF or Markdown file to upload, plus a fixed prompt list in the capture script.
Deterministic input is what makes figure 6 (an allowed *and* a denied gate in one shot)
reproducible rather than lucky.

**Step 3 — image post-processing.** ImageMagick (already used on the NJFA project) to
trim, cap width at 1600 px, and strip EXIF:
`magick in.png -strip -resize 1600x> out.png`. Keep PNG — screenshots of text
compress badly and blur under JPEG. Budget ~200–400 KB per figure; the current PDF is
70 KB, so expect roughly a 2.5–4 MB PDF and say so up front.

**Step 4 — write the section.** ~900–1200 words in `docs/technical-report.md` before
the Threat Model heading, structured as: opening paragraph on what the interface is for
→ orientation (fig 1) → sidebar and hierarchy (fig 2) → composing a turn and the
absent mode picker (fig 3) → what happens when the agent wants the web, consent and
gates (figs 4–6) → documents (fig 7) → account, persistence, portability (fig 8) →
a short closing paragraph tying every visible control back to §2's obligation.

**Step 5 — YAML and float discipline.** Add to `header-includes`:
`\usepackage{float}`, `\floatplacement{figure}{H}`, and
`\usepackage[export]{adjustbox}` if any figure needs a frame. Add a top-level
`fig-cap-location: bottom`. Give figures a consistent width by appending
`{width=90%}` (or `{width=60%}` for the two dialog crops, which are narrow) to each
image — pandoc honours this attribute syntax and it prevents a 1600 px PNG from blowing
past the text block.

**Step 6 — build script.** Commit `docs/build_report.sh`:

```bash
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
pandoc technical-report.md -o technical-report.pdf \
  --pdf-engine=xelatex --resource-path=.:images
```

`--resource-path` is what lets the Markdown use `images/ui-01-...png` while remaining
buildable from any cwd.

**Step 7 — verify.** Rebuild; then check with `pdfinfo` that the page count grew as
expected and confirm by eye that (a) no figure floated away from its paragraph, (b) no
figure overflows the margin, (c) captions are numbered and sequential, (d) the TOC still
lists the renumbered sections correctly, and (e) **no personal data is visible in any
image**.

---

## 5. Risks

- **Figure rot.** Screenshots go stale the moment the UI moves. Mitigated by the
  committed capture script; note in `README.md` that `scripts/capture_ui.py` should be
  re-run after UI changes.
- **Stub-backend artefacts.** Running under `NOIR_BACKEND=stub` may render placeholder
  answer text that looks odd in a figure. If so, capture against the live router with a
  benign prompt and scrub — but stub first, since it needs no egress.
- **Float drift.** Addressed by `[H]` placement, but eight `H` floats in a short section
  can create underfull pages. If the layout suffers, relax the two least important
  figures back to `[htbp]`.
- **Repository weight.** ~3 MB of PNGs. Acceptable; but do not commit the intermediate
  full-resolution captures, only the processed `docs/images/` set.
- **Scope creep.** The report is an architecture document. The section documents the
  interface *as evidence of the architecture* — it must not become a user manual.
