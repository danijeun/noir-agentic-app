"""Client-side extraction: file bytes -> plain text. No model call, no network.

Pure parsing only. PDFs -> embedded text (pypdf); .docx -> paragraphs;
text/code/markdown -> read as-is. Scanned PDFs and images have no embedded
text — we surface a note rather than reaching for a cloud OCR service (that
would be new egress, forbidden by CLAUDE.md §2). Local OCR could be added
behind an optional dep, but it is out of scope until needed."""
from __future__ import annotations

import io
from pathlib import PurePosixPath

from noir_agentic_demo.documents.types import ExtractedDoc

# Extensions we read straight as UTF-8 text (code, notes, config, data).
_TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".log",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".c", ".h", ".cpp", ".hpp",
    ".go", ".rs", ".rb", ".php", ".swift", ".kt", ".scala", ".sh", ".bash",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".xml", ".html", ".css",
    ".sql",
}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tiff", ".webp"}

# Known binary formats we have no parser for. Reading these "as text" yields
# mojibake chunks that pollute retrieval while looking ingested — an honest
# note lets the UI (and the file manifest) say the content is unreadable.
_UNSUPPORTED_EXTS = {
    ".xlsx", ".xls", ".pptx", ".ppt", ".doc", ".odt", ".ods", ".odp",
    ".zip", ".gz", ".tar", ".rar", ".7z", ".exe", ".dll", ".so", ".bin",
    ".mp3", ".mp4", ".wav", ".mov", ".avi",
}

# Fallback binary sniff for unknown extensions: if this fraction of the decoded
# text is U+FFFD replacement characters, it was never text to begin with.
_BINARY_REPLACEMENT_RATIO = 0.10


def extract(name: str, data: bytes) -> ExtractedDoc:
    """Dispatch on file extension. Always returns an ExtractedDoc; failures and
    empty extractions become a `note` rather than an exception, so one bad
    upload never breaks ingest."""
    ext = PurePosixPath(name).suffix.lower()
    try:
        if ext == ".pdf":
            text, note = _extract_pdf(data)
        elif ext == ".docx":
            text, note = _extract_docx(data)
        elif ext in _IMAGE_EXTS:
            text, note = "", "image file — no embedded text (local OCR not enabled)"
        elif ext in _UNSUPPORTED_EXTS:
            text, note = "", f"unsupported format ({ext}) — content not readable"
        else:
            # Default: treat as text. Covers _TEXT_EXTS and unknown extensions.
            text, note = _extract_text(data, ext)
    except Exception as exc:  # noqa: BLE001 — degrade gracefully, never crash ingest
        text, note = "", f"could not extract ({type(exc).__name__})"

    text = text.strip()
    if not text and not note:
        note = "no extractable text"
    return ExtractedDoc(name=name, text=text, n_chars=len(text), note=note)


def _extract_text(data: bytes, ext: str) -> tuple[str, str]:
    text = data.decode("utf-8", errors="replace")
    if (
        ext not in _TEXT_EXTS
        and text
        and text.count("�") / len(text) > _BINARY_REPLACEMENT_RATIO
    ):
        return "", "binary file — no extractable text"
    note = "" if ext in _TEXT_EXTS else "read as plain text"
    return text, note


def _extract_pdf(data: bytes) -> tuple[str, str]:
    from pypdf import PdfReader  # local import: only needed when a PDF arrives

    reader = PdfReader(io.BytesIO(data))
    pages = [(p.extract_text() or "").strip() for p in reader.pages]
    text = "\n\n".join(p for p in pages if p)
    if not text:
        return "", "scanned PDF, no extractable text (local OCR not enabled)"
    return text, f"{len(reader.pages)} page(s)"


def _extract_docx(data: bytes) -> tuple[str, str]:
    from docx import Document  # local import: only when a .docx arrives

    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts), f"{len(doc.paragraphs)} paragraph(s)"
