"""Render the design-canvas diagram artboard to a PNG for the report.

The artboard is authored once, in design/Main.dc.html, and used two ways: as an
editable artboard on the published canvas, and as figure art in
docs/technical-report.md. This strips the Design Component wrapper (<x-dc> and
<helmet>, which only the canvas runtime understands) and renders what is left as
an ordinary page, so there is one source of truth rather than two drifting
copies.

    ~/.venvs/noir-demo/bin/python scripts/render_diagram.py
"""
from __future__ import annotations

import re
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "design" / "Main.dc.html"
OUT = ROOT / "docs" / "images" / "architecture.png"
SCALE = 2  # rendered at 2x, then placed at ~160mm wide in the report


def standalone(source: str) -> str:
    """Turn the .dc.html into a plain page: drop the runtime <script src>, and
    unwrap <x-dc>/<helmet> so the styles and markup render directly."""
    source = re.sub(r'<script src="\./support\.js"></script>', "", source)
    source = source.replace("<x-dc>", "").replace("</x-dc>", "")
    source = source.replace("<helmet>", "").replace("</helmet>", "")
    return source


def main() -> None:
    page_html = standalone(SRC.read_text())
    tmp = ROOT / "design" / ".render.html"
    tmp.write_text(page_html)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_context(device_scale_factor=SCALE).new_page()
            page.goto(tmp.as_uri())
            page.wait_for_timeout(1500)  # let the webfont land
            page.locator("body > div").first.screenshot(path=str(OUT))
            browser.close()
    finally:
        tmp.unlink(missing_ok=True)
    print(f"wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size / 1000:.0f} KB)")


if __name__ == "__main__":
    main()
