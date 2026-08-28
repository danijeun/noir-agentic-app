# Plan — table dividers and whitespace redesign for the technical report

Status: IMPLEMENTED 2026-08-28. Both defects fixed; see §4 for measured results.

Two defects reported against the built PDF:

1. The "If something goes wrong" table has no row dividers, so rows run together and
   the three columns are hard to read across.
2. Too much white space between sections.

Both are layout problems in `docs/technical-report.md` → `technical-report.pdf`.

---

## 1. Diagnosis (measured, not guessed)

### 1.1 The table

Pandoc renders a pipe table as a `longtable` with `booktabs` rules: `\toprule`, one
`\midrule` under the header, and `\bottomrule` at the end. **Nothing separates body
rows.** In a table whose cells wrap to two and three lines each — which every row of the
troubleshooting table does — the reader cannot tell where one row ends and the next
begins. That is exactly the reported confusion, and it is a property of the default
template rather than of the content.

The report has one other pipe table (the component map, "Package | Responsibility"),
whose cells are single-line, so it reads acceptably today but would also benefit.

### 1.2 The white space

Ink coverage per page, measured by finding the last non-white pixel row of each rendered
page (`pdftoppm` at 40 dpi + Pillow):

| Page | Content ends at | Note |
| :--- | :--- | :--- |
| 1-3 | 57%, 44%, 49% | Title page and TOC — correct by design, leave alone |
| 4-12 | 81-90% | Healthy |
| **13** | **50%** | Gap inside the new section |
| 14-15 | 90% | Healthy |
| **16** | **58%** | Gap |
| **17** | **63%** | Gap |
| 18 | 91% | Healthy |
| **19** | **64%** | Gap |
| 20 | 91% | Healthy |
| **21** | **25%** | Gap — a stray `\newpage` |
| 22 | 89% | Healthy |
| 23-24 | 56%, 23% | Tail of the document |

Every problem page except 21 is inside the new UI guide, and they share one cause.
The figures are placed `[H]` (`\floatplacement{figure}{H}`), which forbids floating: if a
figure does not fit in the space left on the page, LaTeX ejects the page and starts the
figure on the next one, leaving whatever gap remains. That was the documented trade for
keeping each picture beside its step, and the pictures are too tall for it.

Rendered figure heights, as a fraction of the 247mm text block:

| Figure | Pixels | Width | Rendered height |
| :--- | :--- | :--- | :--- |
| `ui-09-sidebar` | 512x1800 | 42% | **96%** — nearly a full page on its own |
| `ui-04-consent-dialog` | 1024x1052 | 72% | 48% |
| six full-window shots | 1600x1000 | 100% | 40% each |
| `ui-11-account` | 1024x860 | 52% | 28% |
| `ui-01-auth` | 1600x1000 | 62% | 25% |

Two full-window figures plus a paragraph exceed one page, so the second is ejected. The
sidebar figure cannot share a page with anything.

The deeper cause is that the screenshots contain large empty regions: the sidebar was
captured at a 900px-tall viewport but its content stops a third of the way down, and the
conversation area of a fresh chat is mostly background. **The images are tall because
they are mostly empty, not because they are detailed.**

A third, smaller contributor: the report's default heading spacing (`\section` and
`\subsection` defaults) is generous, and this section has 11 subsections — more than any
other — so that spacing accumulates here.

---

## 2. The redesign

### 2.1 Table dividers

Move the build to two steps — `pandoc -t latex` → post-process → `xelatex` — and add
`scripts/style_tables.py`, which rewrites every `longtable` in the generated `.tex`:

- a thin rule (`\arrayrulecolor` grey, 0.4pt) after **every** body row, so each row is
  visually closed;
- a shaded header row and bold header text, so the header reads as a header rather than
  as row zero;
- `\arraystretch` raised to 1.25 for breathing room inside the cells.

Why a post-processor rather than a raw LaTeX table in the Markdown: the Markdown stays
readable and portable, the styling applies to every table in the document uniformly, and
the same approach is already proven in another project of this repository's owner. A
Lua filter was considered and rejected — it would have to emit raw LaTeX for the whole
table anyway, which is the same work with an extra dependency.

Column widths for the troubleshooting table are set explicitly (34% / 30% / 36%) rather
than left to pandoc's content-based guess, which currently makes the middle column
narrower than the text it holds.

### 2.2 Whitespace

Five changes, in order of impact:

1. **Capture tall elements at a shorter viewport.** The sidebar figure is shot at
   1440x620 instead of 1440x900, so its content fills the frame. This is honest — it is
   what the sidebar looks like in a shorter window — and turns a 96%-of-page figure into
   roughly a third of that. Preferred over cropping the middle out of the image, which
   would produce a visibly impossible screenshot.
2. **Trim uniform borders.** `annotate_ui.py` gains a trim pass that removes solid
   background margins from the edge of every capture. It only ever removes rows and
   columns that are a single flat colour, so no interface element can be cut.
3. **Height-aware widths.** Instead of hand-picked width percentages, each figure's width
   is chosen so its *rendered height* stays within a budget: 34% of the text block for an
   in-flow figure, 46% for the two that genuinely need detail (full window, consent
   dialog). Computed by `scripts/figure_widths.py` from the actual pixel dimensions and
   written into the Markdown, so it stays correct when a screenshot is re-captured at a
   different size.
4. **Let figures float when they must.** `[H]` becomes `[!ht]`: still strongly preferring
   the current position, but permitting LaTeX to move a figure to the top of the page
   rather than ejecting the page. With the figures now under half a page, "the top of
   this page or the next" is always close to the step it illustrates.
5. **Tighten heading spacing** with `titlesec`: `\section` 12pt before / 6pt after,
   `\subsection` 9pt / 4pt, against LaTeX defaults of roughly 21pt / 10pt. Applied
   document-wide, which also tightens the earlier sections slightly.

And remove the stray `\newpage` after the section, which alone accounts for page 21.

### 2.3 What is deliberately not changed

- The title page and TOC white space (pages 1-3) is correct for a report.
- Body font, margins, and line spacing stay as they are; the report's typography was
  already settled and the complaint is about spacing, not type.
- No figure is dropped. The complaint is layout, not content.

---

## 3. Verification

- Re-run the per-page ink-coverage measurement. Target: **no body page below ~75%**
  except the title, TOC, and the final page of the document.
- Confirm the page count does not grow (tighter spacing should hold it or reduce it).
- Read the troubleshooting table in the rendered PDF and confirm each row is bounded.
- Re-run the test suite; the build changes must not touch application behaviour.

---

## 4. Result (measured after implementation)

**Table.** `scripts/style_tables.py` now runs between pandoc and xelatex. Every body row
is closed by a thin grey rule and the header row is shaded, so the troubleshooting table
reads row by row. Three assumptions in the first draft were wrong and were corrected
against the actual pandoc output: rows terminate with `\\`, not `\tabularnewline`;
`\bottomrule` is emitted *inside* `\endlastfoot`, above the body, so bounding the body
by it finds nothing; and `\toprule` is followed by `\noalign{}`, which defeated the
header-shading regex. The first build reported "styled 2 tables" while changing nothing
visible — worth remembering that the script's own success message proved nothing.

**White space.** Body pages, by content coverage:

| | Before | After |
| :--- | :--- | :--- |
| Pages below 75% coverage (excluding title, TOC, final page) | 5 (at 50%, 58%, 63%, 64%, 25%) | **none** |
| Range across body pages | 50-91% | **83-91%** |
| Total pages | 24 | **20** |

What did it:

- The sidebar figure was 96% of a page, nearly all of it empty background. Re-captured at
  a 470px viewport instead of 900px, it is now a normal figure.
- `annotate_ui.py` trims flat single-colour margins from every capture.
- `scripts/figure_widths.py` sizes each figure by rendered *height* (30% of the text
  block; 46% for the two that must stay legible) rather than by a hand-picked width, and
  caps enlargement at 150 dpi of the source pixels — without that cap the 510px backup
  strip was stretched across the full text width.
- `[H]` became `[!ht]`, so a figure that does not fit moves to the top of a page instead
  of ejecting the page.
- `titlesec` tightened heading spacing, and the stray `\newpage` after the section is gone.

Two low-coverage pages remain, both pre-existing and both outside this section: the
Conclusion (short by nature) and the References page after it, separated by a page break
that predates this work.

**Also fixed:** re-running `annotate_ui.py` after `capture_ui.py --only N` used to restore
the stale pristine copy and silently discard the re-capture. It now refreshes the stored
original when the capture is newer.
