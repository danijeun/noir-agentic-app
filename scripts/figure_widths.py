"""Set each figure's width so its RENDERED HEIGHT fits a budget.

Hand-picked width percentages go wrong the moment a screenshot is re-captured at
a different aspect ratio: a tall image at a modest width can occupy most of a
page, and with figures pinned near their text that forces LaTeX to eject the page
and leave a large gap. Sizing by height instead of width makes the page layout a
property of the build rather than of remembering to re-tune a number.

    python scripts/figure_widths.py docs/technical-report.md
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from PIL import Image

# A4 with 25mm margins.
TEXT_W_MM, TEXT_H_MM = 160.0, 247.0

# Fraction of the text block a figure may occupy vertically. Two figures carry
# detail that has to stay readable and are allowed more.
DEFAULT_BUDGET = 0.30
BUDGETS = {
    "ui-02-full-window.png": 0.46,  # the orientation figure; must stay legible
    "ui-04-consent-dialog.png": 0.46,  # the key privacy figure
    # A sidebar is inherently narrow and tall; at the default budget it shrinks
    # to a width where its own labels stop being readable.
    "ui-09-sidebar.png": 0.42,
    # The architecture diagram is the report's one full-page-class figure: its
    # labels have to stay above 8pt in print, which sets the width, not the
    # height budget.
    "architecture.png": 0.75,
}
MAX_WIDTH_PCT = 100
MIN_WIDTH_PCT = 25  # below this a screenshot is too small to read at all


def main() -> None:
    md = Path(sys.argv[1])
    text = md.read_text()
    images = md.parent / "images"

    def fix(m: re.Match) -> str:
        name = m.group("file")
        path = images / name
        if not path.exists():
            return m.group(0)
        with Image.open(path) as im:
            ratio = im.height / im.width
            im_width = im.width
        budget = BUDGETS.get(name, DEFAULT_BUDGET)
        # width_mm * ratio <= budget * TEXT_H_MM
        max_w_mm = (budget * TEXT_H_MM) / ratio
        # Never enlarge a crop beyond its own resolution: a 510px-wide strip
        # stretched across the text block is a blurry, absurdly large figure.
        # 150 dpi is the floor for a screenshot to still look sharp in print.
        native_w_mm = im_width / 150 * 25.4
        max_w_mm = min(max_w_mm, native_w_mm)
        pct = round(min(MAX_WIDTH_PCT, 100 * max_w_mm / TEXT_W_MM))
        pct = max(MIN_WIDTH_PCT, pct)
        height_pct = 100 * (TEXT_W_MM * pct / 100 * ratio) / TEXT_H_MM
        print(f"  {name:<28} width={pct:>3}%  height={height_pct:4.0f}% of text block")
        return f"{m.group('head')}){{width={pct}%}}"

    out = re.sub(
        r"(?P<head>!\[[^\]]*\]\(images/(?P<file>[\w.-]+))\)\{width=\d+%\}", fix, text
    )
    md.write_text(out)


if __name__ == "__main__":
    main()
