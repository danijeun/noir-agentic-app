// Unit tests for the markdown math preprocessor (src/lib/markdown-math.ts).
// Run with:  cd web && npm test
// (plain node:test — no test framework dependency; TS is type-stripped)
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  escapeMathSpecials,
  normalizeMathDelimiters,
} from "../src/lib/markdown-math.ts";

// --- delimiter normalization -----------------------------------------------

test("inline \\(...\\) becomes $...$", () => {
  assert.equal(
    normalizeMathDelimiters("The loss \\(\\hat{y} - y\\) shrinks."),
    "The loss $\\hat{y} - y$ shrinks.",
  );
});

test("display \\[...\\] becomes $$...$$", () => {
  assert.equal(
    normalizeMathDelimiters("\\[\n\\int_0^1 x^2\\,dx = \\frac{1}{3}\n\\]"),
    "$$\n\\int_0^1 x^2\\,dx = \\frac{1}{3}\n$$",
  );
});

test("multiple inline spans on one line all convert", () => {
  assert.equal(
    normalizeMathDelimiters("Both \\(a\\) and \\(b\\) hold."),
    "Both $a$ and $b$ hold.",
  );
});

test("existing $-form input is left unchanged (idempotent)", () => {
  const src = "Euler: $e^{i\\pi}+1=0$ and\n\n$$x^2$$";
  assert.equal(normalizeMathDelimiters(src), src);
  assert.equal(normalizeMathDelimiters(normalizeMathDelimiters(src)), src);
});

test("prose without math is untouched", () => {
  const src = "# Heading\n\nPlain **bold** text, 50% off, item #3.";
  assert.equal(normalizeMathDelimiters(src), src);
});

// --- code protection ---------------------------------------------------------

test("fenced code blocks are never rewritten", () => {
  const src =
    "Escape it:\n\n```js\nconst re = /\\(foo\\)/; // \\[bar\\]\n```\n\ndone";
  assert.equal(normalizeMathDelimiters(src), src);
});

test("inline code spans are never rewritten", () => {
  const src = "Use `\\(x\\)` literally.";
  assert.equal(normalizeMathDelimiters(src), src);
});

test("math outside a code block still converts when both are present", () => {
  const out = normalizeMathDelimiters(
    "Math \\(x\\) here.\n\n```\nliteral \\(y\\)\n```",
  );
  assert.equal(out, "Math $x$ here.\n\n```\nliteral \\(y\\)\n```");
});

// --- KaTeX-hostile character escaping inside math ----------------------------

test("unescaped # and % inside math are escaped", () => {
  assert.equal(
    normalizeMathDelimiters("Cost \\(O(\\text{#weights}^2)\\) at 5%… \\(5\\%\\)"),
    "Cost $O(\\text{\\#weights}^2)$ at 5%… $5\\%$",
  );
});

test("already-escaped \\# and \\% are not double-escaped", () => {
  assert.equal(escapeMathSpecials("\\#x + \\%y"), "\\#x + \\%y");
});

test("# in prose (markdown heading) is NOT escaped", () => {
  const src = "# Title\n\nSee \\(n\\) items.";
  assert.equal(normalizeMathDelimiters(src), "# Title\n\nSee $n$ items.");
});

test("unicode hyphens inside math normalize to ASCII", () => {
  assert.equal(escapeMathSpecials("k‐fold and non‑breaking"), "k-fold and non-breaking");
  // ...but prose keeps its typography
  const prose = "state‑of‑the‑art results";
  assert.equal(normalizeMathDelimiters(prose), prose);
});

// --- streaming partials -------------------------------------------------------

test("unmatched opener while streaming maps to bare $ so the fragment shows", () => {
  assert.equal(
    normalizeMathDelimiters("So far \\(x + y"),
    "So far $x + y",
  );
  assert.equal(
    normalizeMathDelimiters("Block:\n\\[\n\\sum_i a_i"),
    "Block:\n$$\n\\sum_i a_i",
  );
});

test("prefix stability: every streaming prefix converts without corrupting completed spans", () => {
  const full = "Inline \\(a+b\\) then\n\\[\nc^2\n\\]\nand `\\(code\\)` end.";
  const finalOut = normalizeMathDelimiters(full);
  assert.equal(
    finalOut,
    "Inline $a+b$ then\n$$\nc^2\n$$\nand `\\(code\\)` end.",
  );
  // Completed math spans must render identically in every later prefix — once a
  // span is closed, its converted form never changes as more text streams in.
  for (let i = 16; i <= full.length; i++) {
    const out = normalizeMathDelimiters(full.slice(0, i));
    assert.ok(
      out.startsWith("Inline $a+b$") || i < "Inline \\(a+b\\)".length,
      `prefix ${i} corrupted a completed span: ${JSON.stringify(out)}`,
    );
  }
});

test("table cells with math convert without touching the table pipes", () => {
  assert.equal(
    normalizeMathDelimiters("| f | \\(x^2\\) |\n|---|---|\n| g | \\(2x\\) |"),
    "| f | $x^2$ |\n|---|---|\n| g | $2x$ |",
  );
});
