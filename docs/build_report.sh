#!/usr/bin/env bash
# Build the technical report. --resource-path lets the Markdown reference
# figures as images/ui-01-....png while staying buildable from any directory.
set -euo pipefail
cd "$(dirname "$0")"
pandoc technical-report.md -o technical-report.pdf \
  --pdf-engine=xelatex \
  --resource-path=.:images
echo "built technical-report.pdf"
