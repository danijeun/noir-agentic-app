"""Host-local text utilities: identifier redaction, tokenization, and Jaccard
similarity. Shared by document ingest, the loop's duplicate-query gate, and the
quarantine layer. (Formerly also backed a JitRL triplet store, removed as dead
code — the agent recorded experience it never read; see CLAUDE.md.)"""
from __future__ import annotations

import re

_REDACTIONS = [
    re.compile(r"sk_(?:live|test)_[A-Za-z0-9]+"),
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
    re.compile(r"(?:/[\w.-]+){2,}"),  # filesystem paths
    re.compile(r"\b\d{3}[-.]?\d{3}[-.]?\d{4}\b"),  # phone-like
]

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def redact(text: str) -> str:
    for i, pattern in enumerate(_REDACTIONS):
        text = pattern.sub(f"<PII_{i}>", text)
    return text


def tokenize(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text.lower()))


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)
