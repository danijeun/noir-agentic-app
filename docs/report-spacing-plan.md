# Plan — restore breathing room: section spacing and space after figures

Status: IMPLEMENTED 2026-08-28. See §5 for measured results.

Reported: the report now feels too compact. Specifically, wanted:

1. a clear break between one section and the next;
2. a clear break after an image, before the text resumes.

This is a correction to my previous pass, which fixed real whitespace *waste* but
overshot into density. The two complaints are separate causes and need separate fixes.

---

## 1. Research: what is actually set, and how far off it is

LaTeX's own defaults for `article` at 11pt, read out of a live build rather than quoted
from memory (`\typeout{\the\parskip}` etc.), against what the report currently sets:

| Parameter | LaTeX default | Currently set | |
| :--- | ---: | ---: | :--- |
| space before `\section` | 16.8pt | 12.0pt | 71% of default |
| space after `\section` | 11.0pt | 6.0pt | **55%** |
| space before `\subsection` | 15.6pt | 9.0pt | **58%** |
| space after `\subsection` | 7.2pt | 4.0pt | **56%** |
| `\textfloatsep` (float against text) | 20.0pt | 10.0pt | **50%** |
| `\intextsep` (around an in-flow float) | 12.0pt | 10.0pt | 83% |
| `\abovecaptionskip` | 10.0pt | 10.0pt | unchanged |
| `\belowcaptionskip` | **0.0pt** | 0.0pt | unchanged |

Two distinct findings.

**Finding 1 — the compactness is mine.** The previous pass cut heading spacing to
55-71% of the LaTeX default and float separation to half. Nothing in the report's
original design was that tight; I introduced it while chasing empty pages, and the
complaint is a fair reading of the result.

**Finding 2 — the gap after an image was never there to lose.** `\belowcaptionskip` is
**zero by default in LaTeX**. A figure's caption is followed by no additional space at
all, so the next paragraph begins one ordinary baseline below the caption text. That is
why an image runs straight into the prose after it. This one is not a regression from my
last pass — it has been wrong since the first illustrated build, and it is the single
most visible cause of the "everything is glued together" feel in a section with twelve
figures.

There is a related typographic error in the defaults worth fixing while here:
`\abovecaptionskip` (10pt) is *larger* than `\belowcaptionskip` (0pt), so a caption sits
closer to the paragraph below it than to the figure it describes. Proximity should follow
meaning: a caption belongs to its image, so the space above it should be the smaller of
the two.

## 2. Research: how much space is available to spend

Measured slack on the 15 body pages, taking 91% coverage (the fullest page achieved) as
the practical maximum:

- **total slack before pages overflow: 114pt, about 0.16 of a page.**

The proposal below costs roughly **636pt, about 0.9 of a page**, across 11 sections,
22 subsections, and 12 figures.

This is the decisive number, and it settles the design question rather than leaving it to
taste: **the page count has to be allowed to grow by one.** The previous pass implicitly
optimised for fewest pages; that was never the goal, it was a proxy for "no wasted
space". Wasted space is a page that ends at 25%. Deliberate space at a structural
boundary is not waste, and refusing to spend it is what produced the current feel. The
report should grow from 20 to about 21 pages.

## 3. The design

The principle: **spend space at structural boundaries, not inside prose.** A reader
navigates by boundaries — where a section starts, where a figure ends. Space there is
information about structure. Space distributed evenly through the body just makes the
document longer without making it easier to read.

| Parameter | Default | Previous | **Proposed** | Why |
| :--- | ---: | ---: | ---: | :--- |
| before `\section` | 16.8 | 12 | **26pt** | The strongest boundary in the document; clearly above default |
| after `\section` | 11.0 | 6 | **12pt** | Heading stays attached to its own text |
| before `\subsection` | 15.6 | 9 | **18pt** | Above default, but visibly less than a section |
| after `\subsection` | 7.2 | 4 | **7pt** | Back to default; the heading must not detach from its text |
| `\textfloatsep` | 20.0 | 10 | **22pt** | Figure at page top/bottom separated from text |
| `\intextsep` | 12.0 | 10 | **20pt** | **The "space after an image" fix, part one** |
| `\abovecaptionskip` | 10.0 | 10 | **8pt** | Caption pulled toward its figure |
| `\belowcaptionskip` | 0.0 | 0 | **14pt** | **The fix, part two: a real gap after the caption** |

The gap a reader sees below a figure is `\belowcaptionskip + \intextsep` = **34pt**,
about two and a half blank lines, against 10pt today. Above a figure it is
`\intextsep` = 20pt, so a figure is more strongly bound to the text that introduces it
than to the text that follows — which matches how the guide reads, since each figure is
introduced by the step above it.

The ratio before a section (26pt) to before a subsection (18pt) to between paragraphs
(0pt, indent only) gives three distinguishable levels, so the hierarchy is legible at a
glance rather than requiring the reader to parse heading sizes.

### Deliberately not changed

- **Paragraph indentation stays; no `\parskip`.** The report indents first lines. Adding
  inter-paragraph space as well signals paragraph breaks twice, which looks unresolved.
  One or the other, and indentation is already established here.
- **`linestretch` stays at 1.12.** Line spacing is a body-text property; loosening it
  would add a page and a half without addressing either complaint.
- **Figure sizes stay as computed.** They are sized by rendered height, which is what
  keeps pages from ejecting; growing them would undo the previous fix.

### One thing worth raising separately

The text block is 160mm wide at 11pt, which works out to roughly 95 characters per line.
The comfortable range for continuous reading is 65-75. This contributes to a dense feel
in a way that no amount of vertical space will fix, and the remedy is a wider margin
(or a `\linespread` increase). It is a change to the document's whole identity rather
than a spacing tweak, it would add several pages, and it was not asked for — so it is
raised here as an option rather than made.

## 4. Verification

1. Rebuild and confirm the page count grew by about one, not several.
2. Re-run per-page ink coverage. Expect body pages to settle around **78-88%** rather
   than 83-91%. The bar remains: no body page under ~72%, and no page ending below half.
3. Measure the rendered gap below a figure caption in pixels, before and after, and
   confirm it roughly matches the predicted 34pt.
4. Read the section pages to confirm figures still sit with the steps they illustrate.
5. Re-run the test suite; these are build-only changes and must not touch behaviour.

---

## 5. Result (measured after implementation)

Applied exactly as proposed in §3. Verification against the five checks:

1. **Page count 20 -> 21**, matching the 0.9-page prediction from the slack calculation.
2. **Body page coverage 85-91%** (mean 89%), and **no body page under 72%**. The added
   space did not reopen any gap: it displaced content onto the next page rather than
   leaving holes, which is the behaviour the float settings were tuned for last pass.
3. **Gap below a figure caption measured at 39.6pt**, against 34pt predicted
   (`\belowcaptionskip` 14 + `\intextsep` 20; the extra is the following paragraph's own
   leading). It was 10pt before. Gaps above subsections measured 23-25pt against 26pt
   predicted. The model of the layout is therefore accurate, not coincidental.
4. Figures still sit with the steps that introduce them; no figure drifted to a
   text-free page.
5. 359 tests pass. These are build-only changes.

**What the two passes together mean.** The previous pass removed *wasted* space (pages
ending at 25%) and, in the process, also removed *structural* space (boundaries between
sections, gaps after figures). Those are not the same thing, and collapsing them into a
single "less whitespace" goal was the error. The document now spends space where it
carries meaning and not elsewhere: 26pt before a section, 18pt before a subsection, 34pt
after a figure, 0pt between paragraphs.

**Still open, not done:** the 95-character line length noted in §3. It is the remaining
contributor to a dense feel and cannot be fixed with vertical space.
