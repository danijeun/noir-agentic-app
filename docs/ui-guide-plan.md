# Plan — a "Using the Application" user guide section, with screenshots, for the technical report

Status: IMPLEMENTED 2026-08-28. The section is live in `docs/technical-report.md`
(section 7, "Using the Application", 12 figures) and the report builds to 24 pages.
This file is kept as the design record; see §8 for what changed during the build.
Target document: `docs/technical-report.md` → `docs/technical-report.pdf`.

**Goal (stated by the user):** a section that teaches a reader how to actually *use* the
application without running into problems, with pictures so the guide is easy to follow.
This is a **user guide**, not an architecture chapter about the interface. Where the rest
of the report explains *why* the system is built as it is, this section explains *what to
click and what to expect* — and what to do when something looks wrong.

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

**The application being documented.** React 19 + assistant-ui SPA in `web/`, built with
Vite and served same-origin by the FastAPI bridge:

```
(cd web && npm install && npm run build)
uvicorn noir_agentic_demo.api.server:app --host 127.0.0.1 --port 8000
```

Surface inventory taken from `web/src` (labels quoted verbatim from the code), which is
also the checklist of everything a user can touch and therefore everything the guide
must cover:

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
consent toggle beside the "+" button. A user who has read the architecture chapters will
go hunting for a mode selector and not find one, so the guide must say plainly: you do
not choose a mode, the agent decides, and here is the one toggle that governs it.

**Known rough edges worth pre-empting in a troubleshooting subsection** (drawn from the
project's own history, so these are real, not hypothetical):

- On iOS/Safari, a tap on the consent dialog could be swallowed by the keyboard —
  users saw "nothing happened" (see `docs/safari-consent-plan.md`).
- Answers stop generating with no error if the upstream router is having an outage;
  the symptom is an empty answer rather than a message.
- Uploading several files at once historically split them across chats, and a large
  corpus could starve a non-dominant file from retrieval.
- Attaching a file does not by itself mean every later question is about that file.

Each of these becomes one short "if you see X, do Y" entry.

**Screenshot tooling.** `playwright` is **not** in the default python
(`/home/jeun/ml-env`) but **is** importable from `~/.venvs/noir-demo` (the project venv,
per `CLAUDE.md` §5), and Playwright's Chromium builds are already cached in
`~/.cache/ms-playwright` (chromium-1223/1228 + headless shell). So scripted, repeatable
capture is available with no new install and no new egress.

---

## 2. Design decisions

1. **Placement — a new section 6, "Using the Application"**, between *Prompt
   Architecture* (§5) and *Threat Model and Limitations* (§6, which becomes §7). It sits
   after the mechanism is explained and before the caveats, and a reader who only wants
   the guide can jump straight to it from the table of contents. Sections after it
   renumber automatically (`numbersections: true`). *Alternative if it grows past ~4
   pages:* move it to an appendix after References, so the architecture argument stays
   continuous. Decide once the section is drafted.
2. **Register: a task-oriented walkthrough.** Plain, direct, second person ("click",
   "you'll see"), short paragraphs, numbered steps where an order genuinely matters.
   Every subsection answers "how do I do X" rather than "why is X built this way". Where
   a control exists for a privacy reason, one sentence explains the reason — a user who
   understands *why* the consent dialog appears will not click through it blindly — but
   the explanation serves the instruction, not the other way round.
3. **Structure by task, not by component.** The subsections follow the order a new user
   meets the app, so it can be read start to finish on first use and dipped into later.
4. **Figures carry the instructions.** Pictures are the point of this section, so it gets
   more of them than a normal chapter and they sit next to the step they illustrate.
   Pandoc turns `![Caption](path)` on its own paragraph into a floating LaTeX `figure`
   with `\caption`. Add `fig-cap-location: bottom` and — because floats drift badly and a
   guide's picture must stay with its step — `\usepackage{float}` plus
   `\floatplacement{figure}{H}` in `header-includes`.
5. **Captions do work.** In a user guide a caption is not a label. Write "The consent
   dialog. Review the minimal query, then Allow or Deny" rather than "Consent dialog".
6. **Call out the exact control.** Where a figure shows a dense screen, annotate the
   relevant control with a coloured rectangle and a number keyed to the numbered steps in
   the text. Done in post-processing (ImageMagick `-draw`) from coordinates emitted by
   the capture script, so annotations survive a re-capture.
7. **Screenshots are scripted, never hand-taken.** A committed Playwright script means
   the figures can be regenerated after any UI change instead of silently rotting.
8. **Privacy review of the images themselves.** This is a privacy report; a leaked
   personal email address or real conversation in a figure would be an embarrassing
   contradiction. Capture runs against a **seeded demo account** with a neutral
   identity, and every image gets eyeballed before commit.

---

## 3. Section outline

Working title: **Using the Application**. Roughly 1,400–1,800 words across these
subsections, each pairing steps with its figure.

1. **Before you start** — what you need (a browser at `http://127.0.0.1:8000`), and one
   sentence on what the app is for. *Fig 1.*
2. **Signing in** — create an account, sign in, Google sign-in, password reset. *Fig 2.*
3. **The main screen** — the three regions (sidebar, conversation, composer) named once
   so the rest of the guide can refer to them. *Fig 3, the orientation figure.*
4. **Asking your first question** — type, send, stop generating; what streaming looks
   like; note that there is no mode picker. *Fig 4.*
5. **When the agent wants to search the web** — the consent dialog, what the minimal
   query is, Allow vs Deny, and the auto-search toggle for turning the prompt off.
   *Figs 5 and 6.* The most important subsection: it is the one moment the app asks the
   user to make a privacy decision.
6. **Watching it think** — expanding the "Thinking" panel. *Fig 7.*
7. **Checking what left your machine** — the "Privacy gate decisions" panel, reading an
   allowed vs a DENIED gate. *Fig 8.*
8. **Working with your own documents** — upload by drag-and-drop or the "+" button, the
   file chips, "Preview", and how to ask questions about a file. *Figs 9 and 10.*
9. **Organising with projects and chats** — new project, project files and instructions,
   moving/renaming chats, "Search chats". *Figs 11 and 12.*
10. **Your account and your data** — account dialog, change password, export a chat,
    import a backup, sign out, delete account. *Figs 13 and 14.*
11. **If something goes wrong** — the troubleshooting table (below). No figure.

---

## 4. Figure inventory (14 figures)

More than an architecture chapter would carry, because here the pictures *are* the
instructions. Every figure is tied to a numbered step in the text.

| # | File | Shows | Subsection |
| --- | --- | --- | --- |
| 1 | `ui-01-landing.png` | The app as first opened in a browser | Before you start |
| 2 | `ui-02-auth.png` | Sign-in / create-account screen | Signing in |
| 3 | `ui-03-full-window.png` | Whole app with the three regions annotated 1–3 | The main screen |
| 4 | `ui-04-composer.png` | Composer: input, "+", auto-search toggle, send/stop | First question |
| 5 | `ui-05-consent-dialog.png` | The per-search consent modal, minimal query highlighted | Web search |
| 6 | `ui-06-autosearch-toggle.png` | The toggle close-up, on and off states side by side | Web search |
| 7 | `ui-07-thinking-panel.png` | "Thinking" disclosure expanded mid-run | Watching it think |
| 8 | `ui-08-run-details.png` | "Privacy gate decisions" with an allowed *and* a DENIED gate | What left your machine |
| 9 | `ui-09-file-upload.png` | Drag-and-drop target / "+" menu mid-upload | Documents |
| 10 | `ui-10-file-preview.png` | File chips on a turn with `FilePreviewDialog` open | Documents |
| 11 | `ui-11-sidebar.png` | Projects accordion expanded above the unfiled "Chats" list | Projects |
| 12 | `ui-12-project-overview.png` | Project files and instructions page | Projects |
| 13 | `ui-13-account.png` | Account dialog: change password, sign out, delete | Account |
| 14 | `ui-14-backup.png` | Export current chat / import a backup | Account |

Figures 3, 4, 5 and 8 get numbered annotation boxes; the rest are clean crops.

---

## 5. Troubleshooting table (drafted from real project history)

| What you see | What it means | What to do |
| --- | --- | --- |
| Consent dialog closes but nothing happens (iPhone/iPad) | The tap was swallowed before the request was sent | Tap once outside the text field first, then Allow |
| Answer stops with no text and no error | The upstream router is unreachable or erroring | Retry; if it persists the service is down, not your session |
| The agent answers from general knowledge instead of searching | It judged the search unnecessary, or you denied consent | Ask explicitly for current/live information, or check the gate panel for a DENIED entry |
| Uploaded file seems ignored | The question did not read as being about that file | Name the file in your question |
| Only one of several uploaded files is used | Retrieval favoured the dominant document | Ask about the other file by name |
| Search never asks permission | Auto-search is on | Toggle it off beside the "+" button |
| Chats disappeared after a restart | The conversation key changed, so the encrypted store cannot be read | Restore the key, or import a chat you exported earlier |

Each row must be verified against current behaviour before publication — several come
from bugs that have since been fixed, and a guide that documents a fixed bug is worse
than one that omits it.

---

## 6. Implementation steps

**Step 1 — capture harness.** Add `scripts/capture_ui.py`, run with
`~/.venvs/noir-demo/bin/python`. It should:

- launch the bridge on a scratch port with `NOIR_BACKEND=stub` and a temp
  `NOIR_CONV_KEY` / temp store dirs, so nothing touches real conversation data;
- open Chromium at a fixed **1440×900, `device_scale_factor=2`** (retina crispness at
  A4 print size), light theme pinned;
- seed a scripted session: register a neutral demo account, create a project, upload a
  fixture document, send a prompt that triggers search (figures 5 and 8) and one that
  does not;
- capture each figure by **element selector** where possible (`locator.screenshot()`),
  falling back to a clipped viewport shot — element shots stay stable across resizing;
- **emit an annotation manifest** (`docs/images/annotations.json`) with the bounding box
  of each control to be called out, read by the post-processing step;
- write PNGs to `docs/images/`, one file per figure, and print a manifest.

Extras: `--only <n>` to re-shoot a single figure, `--headed` for debugging.

**Step 2 — deterministic demo data.** A `scripts/fixtures/ui_demo/` folder with a small
neutral document to upload, plus a fixed prompt list in the capture script.
Deterministic input is what makes figure 8 (an allowed *and* a denied gate in one shot)
reproducible rather than lucky.

**Step 3 — image post-processing.** A small script that reads `annotations.json`, draws
the numbered call-out boxes with ImageMagick, then trims, caps width at 1600 px, and
strips EXIF (`magick in.png -strip -resize 1600x> out.png`). Keep PNG — screenshots of
text compress badly and blur under JPEG. Budget ~200–400 KB per figure; with 14 figures
expect roughly a 4–6 MB PDF, up from the current 70 KB. Flag that to the user before
committing; if it is too heavy, drop to ~10 figures by merging the close-up pairs.

**Step 4 — write the section.** Draft the outline in §3 into
`docs/technical-report.md`, immediately before the Threat Model heading.

**Step 5 — YAML and float discipline.** Add to `header-includes`:
`\usepackage{float}`, `\floatplacement{figure}{H}`, and
`\usepackage[export]{adjustbox}` if any figure needs a frame. Add a top-level
`fig-cap-location: bottom`. Give figures a consistent width by appending
`{width=90%}` (or `{width=55%}` for the narrow dialog and toggle crops) to each image —
pandoc honours this attribute syntax and it prevents a 1600 px PNG from blowing past the
text block.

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

**Step 7 — verify, including a usability pass.** Rebuild; check with `pdfinfo` that the
page count grew as expected, then confirm by eye that (a) every figure sits with the step
it illustrates, (b) nothing overflows the margin, (c) captions are numbered and
sequential, (d) the TOC lists the renumbered sections, (e) **no personal data is visible
in any image**, and (f) — the real test — **follow the guide start to finish against the
running app** and fix every step where the text and the screen disagree. A user guide
that was never walked through is a guess.

---

## 7. Risks

- **Figure rot.** Screenshots go stale the moment the UI moves, and in a step-by-step
  guide a stale picture actively misleads. Mitigated by the committed capture script;
  note in `README.md` that `scripts/capture_ui.py` must be re-run after UI changes.
- **Documenting fixed bugs.** The troubleshooting table is drawn from project history;
  each row must be re-verified against current behaviour or it will send users chasing
  problems that no longer exist.
- **Stub-backend artefacts.** Under `NOIR_BACKEND=stub` the answer text is placeholder
  and may look odd in a figure meant to show a real interaction. If so, capture against
  the live router with a benign prompt and scrub — but try stub first, since it needs no
  egress.
- **Float drift.** Addressed by `[H]` placement, but fourteen `H` floats will create
  underfull pages. Expect to hand-tune: let two or three of the least step-critical
  figures float `[htbp]`.
- **Repository and PDF weight.** ~5 MB of PNGs. Acceptable for a report meant to be read
  on screen; if it must be emailed, cut the figure count rather than the resolution.
- **Register drift.** The surrounding chapters are formal and third-person. The guide is
  deliberately not, and that contrast is correct — but it needs a one-line preamble
  ("This section is a practical walkthrough…") so the shift reads as intentional.

---

## 8. What changed during implementation

The plan survived mostly intact. Five things were different in practice:

1. **13 figures became 12.** The planned "landing page" figure was byte-identical to
   the sign-in figure (an unauthenticated visit lands straight on sign-in, there is no
   separate landing page), and the planned auto-search-toggle close-up was a single
   unreadable 20px glyph. The toggle is covered instead by a numbered call-out on the
   composer figure, where its neighbours give it context.
2. **The stub had to be replaced, not scripted.** `StubClient` replays a *positional*
   script, but several model calls happen per turn that the caller never sees — the mode
   router's chit-chat classifier runs first and ate the first entry, so the loop received
   the wrong reply and the consent dialog never appeared. New `model_client/scripted.py`
   matches each reply against the request *content*, which is order-independent and
   survives pipeline changes. Selected only when `NOIR_STUB_SCRIPT` is set.
3. **Search needed an offline fixture.** Photographing the consent dialog and the gate
   panel means walking the whole search path, which would have made a real Brave request.
   `NOIR_SEARCH_FIXTURE` returns canned results with no HTTP at all. It can only remove
   egress, never add it, and is off unless set.
4. **Figure geometry had to be proportional.** Fixed-size call-out badges sized for a
   2880px window completely covered the 40px icons they pointed at in the cropped
   figures. `annotate_ui.py` now scales stroke, font, and badge to image width and places
   each badge outside its box.
5. **Float tuning was needed, as predicted.** The first build left a half-empty page 19.
   Narrowing five figure widths packed it correctly at the same 24 pages.

Total: 24 pages (was 14), 1.1 MB (was 70 KB) — well under the 4-6 MB the plan feared,
because most figures are element crops rather than full windows.

**Regenerating the figures after a UI change:**

```bash
~/.venvs/noir-demo/bin/python scripts/capture_ui.py   # re-shoot (--only N for one)
~/.venvs/noir-demo/bin/python scripts/annotate_ui.py  # call-outs + print normalisation
./docs/build_report.sh                                 # rebuild the PDF
```
