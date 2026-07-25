// react-markdown escapes embedded HTML as literal text by default (no
// `rehype-raw` in the pipeline — see markdown-text.tsx), which is the safe
// default we want to keep. But models constantly emit a bare `<br>` to force a
// line break, and it's the ONLY way to get one inside a GFM table cell (cells
// can't contain real newlines). Without handling, those render as visible
// `<br>` text.
//
// This plugin whitelists *only* the bare `<br>` tag: it rewrites the mdast
// `html` nodes that are exactly a line-break tag into a real `break` node
// (which remark-rehype turns into a native `<br>`). Everything else — `<b>`,
// `<script>`, `<br class=…>` — stays escaped, so no arbitrary-HTML / XSS
// surface is opened and the KaTeX rehype chain is untouched.
import type { Root } from "mdast";
import { visit } from "unist-util-visit";

// Matches a lone break tag only: `<br>`, `<br/>`, `<br />`, `<BR>`. Attributes
// (`<br class="x">`) are intentionally excluded and left escaped.
const BR_ONLY = /^<br\s*\/?>$/i;

export function remarkBrToBreak() {
  return (tree: Root): void => {
    visit(tree, "html", (node, index, parent) => {
      if (
        parent &&
        typeof index === "number" &&
        BR_ONLY.test(node.value.trim())
      ) {
        // Replace the raw-HTML node with a real hard-break node. Works in any
        // phrasing context, including table cells.
        parent.children[index] = { type: "break" };
      }
    });
  };
}
