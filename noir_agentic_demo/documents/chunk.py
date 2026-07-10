"""Split extracted text into retrievable chunks.

A large PDF can blow past even Super's working context (128K, §4), and context
is SHARED between input and output — stuff the whole thing in and there is little
room left to generate, plus it balloons cost/latency. So we slice into
overlapping, paragraph-aware windows and let the store retrieve only the relevant
ones per step regardless of how big the model's window is.

Sizing uses the same cheap ~4-chars/token estimate as the context window."""
from __future__ import annotations

from noir_agentic_demo.documents.types import Chunk
from noir_agentic_demo.memory.store import tokenize

CHARS_PER_TOKEN = 4
CHUNK_TOKENS = 350  # ~1.4K chars: big enough to hold a coherent passage
OVERLAP_TOKENS = 60  # carry context across a boundary so facts are not split

_CHUNK_CHARS = CHUNK_TOKENS * CHARS_PER_TOKEN
_OVERLAP_CHARS = OVERLAP_TOKENS * CHARS_PER_TOKEN


def chunk_document(name: str, text: str) -> list[Chunk]:
    """Greedy paragraph packing with character overlap between adjacent chunks.
    Paragraphs longer than the window are hard-split so nothing is dropped."""
    text = text.strip()
    if not text:
        return []

    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    pieces: list[str] = []
    for para in paragraphs:
        if len(para) <= _CHUNK_CHARS:
            pieces.append(para)
        else:
            for i in range(0, len(para), _CHUNK_CHARS):
                pieces.append(para[i : i + _CHUNK_CHARS])

    chunks: list[str] = []
    buf = ""
    for piece in pieces:
        if buf and len(buf) + len(piece) + 2 > _CHUNK_CHARS:
            chunks.append(buf)
            tail = buf[-_OVERLAP_CHARS:] if _OVERLAP_CHARS else ""
            buf = (tail + "\n\n" + piece).strip()
        else:
            buf = (buf + "\n\n" + piece).strip() if buf else piece
    if buf:
        chunks.append(buf)

    return [
        Chunk(doc=name, index=i, text=c, tokens=sorted(tokenize(c)))
        for i, c in enumerate(chunks)
    ]
