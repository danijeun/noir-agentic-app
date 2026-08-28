"""Draw numbered call-out boxes on the captured screenshots, then normalise
them for print.

Reads docs/images/annotations.json (written by capture_ui.py, in pixels of the
captured image) and draws a labelled rectangle per entry. Keeping the geometry
in the capture step means the boxes move with the UI instead of being
hand-placed coordinates that rot on the next redesign.

    ~/.venvs/noir-demo/bin/python scripts/annotate_ui.py

Idempotent: it always redraws from the pristine capture, so running it twice
does not double-draw. Pillow, not ImageMagick, because Pillow is already a
dependency of the venv and needs no shell quoting.
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
IMAGES = ROOT / "docs" / "images"
RAW = IMAGES / "raw"

ACCENT = (255, 176, 46)  # amber: legible on this UI's near-black background
MAX_WIDTH = 1600  # keeps a 2x capture under ~400 KB at A4 column width


def font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def annotate(path: Path, boxes: list[dict]) -> None:
    """Outline each box and number it.

    Sizes are proportional to the image, not fixed: these figures range from a
    full 2880px window to a 1300px toolbar strip, and a badge sized for the
    former covers the icon it is pointing at in the latter. The badge sits
    OUTSIDE its box (above-left, or below when the box is at the top edge) for
    the same reason — several call-outs land on 40px icons."""
    img = Image.open(path).convert("RGB")
    draw = ImageDraw.Draw(img)
    stroke = max(2, round(img.width / 500))
    size = max(14, round(img.width / 55))
    f = font(size)
    pad, badge_h = round(size * 0.45), round(size * 1.5)

    for box in boxes:
        x, y, w, h = box["x"], box["y"], box["w"], box["h"]
        x0, y0 = max(x + stroke, stroke), max(y + stroke, stroke)
        x1 = min(x + w - stroke, img.width - stroke)
        y1 = min(y + h - stroke, img.height - stroke)
        draw.rectangle([x0, y0, x1, y1], outline=ACCENT, width=stroke)

        label = str(box["label"])
        bw = draw.textlength(label, font=f) + pad * 2
        bx, by = x0, y0 - badge_h - stroke
        if by < 0:
            # Box is flush with the top edge, so the badge has to go inside.
            # Put it top-RIGHT: UI text is left-aligned, and a left badge would
            # sit on the first character of whatever the box contains.
            bx, by = x1 - bw - stroke, y0 + stroke
        draw.rectangle([bx, by, bx + bw, by + badge_h], fill=ACCENT)
        draw.text((bx + pad, by + round(size * 0.18)), label, fill=(0, 0, 0), font=f)
    img.save(path)


def main() -> None:
    manifest = IMAGES / "annotations.json"
    ann = json.loads(manifest.read_text()) if manifest.exists() else {}

    # Keep a pristine copy of every capture so re-annotating never compounds.
    RAW.mkdir(exist_ok=True)
    for png in sorted(IMAGES.glob("*.png")):
        pristine = RAW / png.name
        if not pristine.exists():
            Image.open(png).save(pristine)
        else:
            Image.open(pristine).save(png)

    for stem, boxes in ann.items():
        target = IMAGES / f"{stem}.png"
        if target.exists():
            annotate(target, boxes)
            print(f"  annotated {target.name} ({len(boxes)} call-outs)")

    for png in sorted(IMAGES.glob("*.png")):
        img = Image.open(png)
        if img.width > MAX_WIDTH:
            ratio = MAX_WIDTH / img.width
            img = img.resize((MAX_WIDTH, round(img.height * ratio)), Image.LANCZOS)
        img.save(png, optimize=True)  # re-saving also drops capture metadata
    total = sum(p.stat().st_size for p in IMAGES.glob("*.png"))
    print(f"\n{len(list(IMAGES.glob('*.png')))} figures, {total / 1e6:.1f} MB total")


if __name__ == "__main__":
    main()
