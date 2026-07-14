// The model emits standard LaTeX delimiters `\(...\)` (inline) and `\[...\]`
// (display), but remark-math only recognizes `$...$` / `$$...$$`. Worse, before
// remark-math ever runs, CommonMark treats `\(` and `\[` as *escaped
// punctuation* and silently drops the backslash — so the math leaks through as
// raw text (e.g. `(\hat{y})`, `[ \delta ... ]`). We normalize the delimiters to
// the `$`-form in the markdown `preprocess` hook, which runs on the raw string
// BEFORE markdown parsing. Fenced code blocks and inline code are left
// untouched so a literal `\(` inside a code sample is never rewritten.
// KaTeX treats a bare `#` as a macro-parameter character and `%` as a comment,
// and errors on either (even inside `\text{...}`) — with throwOnError:false it
// then renders the raw source in red. The model writes things like
// `O(\text{#weights}^2)`, so escape unescaped `#`/`%` to `\#`/`\%` INSIDE math
// only (escaping them in prose would break Markdown headings / be wrong).
export function escapeMathSpecials(inner: string): string {
  return (
    inner
      // KaTeX has no metrics for Unicode hyphens (U+2010 ‐, U+2011 non-breaking
      // ‑) and warns/renders them poorly in math; the model emits them inside
      // math text. Normalize to an ASCII hyphen-minus (math-only, so prose
      // typography is untouched).
      .replace(/[‐‑]/g, "-")
      .replace(/(^|[^\\])([#%])/g, (_m, prev, ch) => `${prev}\\${ch}`)
  );
}

export function normalizeMathDelimiters(text: string): string {
  return text
    .split(/(```[\s\S]*?```|`[^`\n]*`)/g)
    .map((segment, i) =>
      // odd indices are the captured code spans/blocks — leave them verbatim
      i % 2 === 1
        ? segment
        : segment
            // matched pairs first: convert to `$`-form AND sanitize the inner
            // LaTeX so KaTeX-hostile characters render literally.
            .replace(
              /\\\[([\s\S]*?)\\\]/g,
              (_m, inner) => `$$${escapeMathSpecials(inner)}$$`,
            )
            .replace(
              /\\\(([\s\S]*?)\\\)/g,
              (_m, inner) => `$${escapeMathSpecials(inner)}$`,
            )
            // leftover unmatched openers/closers (a block still streaming in):
            // map the bare delimiter so the partial fragment still shows.
            .replace(/\\\[|\\\]/g, () => "$$")
            .replace(/\\\(|\\\)/g, () => "$"),
    )
    .join("");
}
