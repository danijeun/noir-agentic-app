#!/usr/bin/env bash
# Build the technical report.
#
# Two steps rather than one: pandoc emits LaTeX, style_tables.py adds a rule
# after every table row (pandoc's booktabs output separates nothing between body
# rows, which makes multi-line tables unreadable), then xelatex runs twice so the
# table of contents and any longtable column widths settle.
set -euo pipefail
cd "$(dirname "$0")"

BUILD=build
mkdir -p "$BUILD"

pandoc technical-report.md -o "$BUILD/technical-report.tex" \
  --standalone \
  --resource-path=.:images

python3 ../scripts/style_tables.py "$BUILD/technical-report.tex"

# xelatex is run from docs/ so image paths resolve; -halt-on-error so a broken
# build fails loudly instead of producing a stale PDF.
for _ in 1 2; do
  xelatex -halt-on-error -interaction=batchmode \
    -output-directory="$BUILD" "$BUILD/technical-report.tex" >/dev/null
done

cp "$BUILD/technical-report.pdf" technical-report.pdf
echo "built technical-report.pdf"
