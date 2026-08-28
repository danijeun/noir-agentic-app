"""Give every table in the generated LaTeX a rule after each body row.

Pandoc emits booktabs longtables: a rule on top, one under the header, one at the
bottom, and nothing between body rows. In a table whose cells wrap to two or
three lines each — the troubleshooting table does — rows run together and the
reader cannot track a row across its columns.

This rewrites the .tex between pandoc and xelatex rather than putting raw LaTeX
in the Markdown, so the source stays readable and every table is styled the same
way.

    python scripts/style_tables.py build/technical-report.tex
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

# Injected once, before \begin{document}.
PREAMBLE = r"""
% --- table styling (scripts/style_tables.py) ---------------------------------
\usepackage{colortbl}
\definecolor{headerfill}{gray}{0.92}
\definecolor{rulegrey}{gray}{0.75}
% A thin grey rule closing a body row. \noalign so it can be issued between rows.
\newcommand{\rowsep}{\noalign{\vskip1pt}\arrayrulecolor{rulegrey}\hline
  \arrayrulecolor{black}\noalign{\vskip1pt}}
\renewcommand{\arraystretch}{1.25}
% -----------------------------------------------------------------------------
"""


def style_header(block: str) -> str:
    """Shade the header row.

    Pandoc writes `\\toprule\\noalign{}`, not a bare `\\toprule`, and the header
    cells are minipages — so the colour has to be declared before the row starts,
    immediately after the top rule."""
    return re.sub(
        r"(\\toprule\\noalign\{\}\n)", r"\1\\rowcolor{headerfill}\n", block, count=1
    )


def add_row_rules(block: str) -> str:
    """Insert \\rowsep after every body row.

    The body is what follows the running-head/foot declarations: pandoc puts
    `\\bottomrule` inside `\\endlastfoot`, ABOVE the body, so bounding the body by
    `\\bottomrule` finds nothing. It ends at `\\end{longtable}`.

    Rows terminate with `\\\\` at end of line. The final row is skipped — the
    table's own bottom rule already closes it, and a rule there would print
    double."""
    for marker in (r"\endlastfoot", r"\endhead", r"\midrule"):
        start = block.find(marker)
        if start != -1:
            start += len(marker)
            break
    else:
        return block
    end = block.find(r"\end{longtable}")
    if end == -1 or end < start:
        return block

    head, body, tail = block[:start], block[start:end], block[end:]
    lines = body.split("\n")
    ends_row = [i for i, ln in enumerate(lines) if ln.rstrip().endswith("\\\\")]
    out = []
    for i, ln in enumerate(lines):
        out.append(ln)
        if i in ends_row and i != (ends_row[-1] if ends_row else -1):
            out.append(r"\rowsep")
    return head + "\n".join(out) + tail


def main() -> None:
    path = Path(sys.argv[1])
    tex = path.read_text()

    if "style_tables.py" not in tex:
        tex = tex.replace(r"\begin{document}", PREAMBLE + "\n" + r"\begin{document}", 1)

    out, cursor, count = [], 0, 0
    for m in re.finditer(r"\\begin\{longtable\}.*?\\end\{longtable\}", tex, re.S):
        out.append(tex[cursor : m.start()])
        block = add_row_rules(style_header(m.group(0)))
        out.append(block)
        cursor = m.end()
        count += 1
    out.append(tex[cursor:])
    path.write_text("".join(out))
    print(f"  styled {count} table(s)")


if __name__ == "__main__":
    main()
