// Tests for the <br> remark plugin (src/lib/remark-br.ts).
// Run with:  cd web && npm test
// (plain node:test — no test framework dependency; TS is type-stripped)
import { test } from "node:test";
import assert from "node:assert/strict";

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";

import { remarkBrToBreak } from "../src/lib/remark-br.ts";

// Render exactly as the app does: GFM + our plugin, no rehype-raw.
function render(src) {
  return renderToStaticMarkup(
    React.createElement(Markdown, {
      remarkPlugins: [remarkGfm, remarkBrToBreak],
    }, src),
  );
}

// A real line break renders as a <br> element; the old bug rendered the escaped
// literal `&lt;br&gt;` instead. Assert both directions.
function assertHasRealBreak(html) {
  assert.match(html, /<br\s*\/?>/, `expected a real <br>, got: ${html}`);
  assert.doesNotMatch(html, /&lt;br/, `found escaped literal <br in: ${html}`);
}

test("inline <br> becomes a real line break", () => {
  assertHasRealBreak(render("line one<br>line two"));
});

test("self-closing <br/> and <br /> both convert", () => {
  assertHasRealBreak(render("a<br/>b"));
  assertHasRealBreak(render("a<br />b"));
});

test("uppercase <BR> converts (case-insensitive)", () => {
  assertHasRealBreak(render("a<BR>b"));
});

test("consecutive <br><br> yield two breaks", () => {
  const html = render("a<br><br>b");
  const count = (html.match(/<br\s*\/?>/g) || []).length;
  assert.equal(count, 2, `expected 2 <br>, got ${count}: ${html}`);
});

test("<br> inside a table cell becomes an in-cell line break", () => {
  const html = render("| A | B |\n|---|---|\n| x<br>y | z |");
  assert.match(html, /<td>x<br\s*\/?>\s*y<\/td>/, html);
  assert.doesNotMatch(html, /&lt;br/, html);
});

// Security: the whitelist is <br> ONLY. Other raw HTML must stay escaped so no
// arbitrary-HTML / XSS surface is opened by this plugin.
test("other raw HTML stays escaped (no new HTML surface)", () => {
  const html = render("safe? <script>alert(1)</script> and <b>bold</b>");
  assert.match(html, /&lt;script&gt;/, html);
  assert.match(html, /&lt;b&gt;bold/, html);
  assert.doesNotMatch(html, /<script>/, html);
});

test("<br> with attributes is NOT treated as a break (left escaped)", () => {
  const html = render('a<br class="x">b');
  assert.match(html, /&lt;br/, html);
});
