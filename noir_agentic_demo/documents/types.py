"""Document-ingest contracts. All of this stays on the trusted host — uploaded
files are user-provided input (like the prompt itself), never untrusted web
content, so they are NOT quarantined. They never leave the host except, as
ordinary prompt context, through the Neural Crypto router (CLAUDE.md §2)."""
from __future__ import annotations

from pydantic import BaseModel


class ExtractedDoc(BaseModel):
    """Plain text pulled out of one uploaded file, entirely client-side."""

    name: str
    text: str
    n_chars: int = 0
    note: str = ""  # e.g. "scanned PDF, no extractable text" — surfaced in UI


class Chunk(BaseModel):
    """One retrievable slice of a document. LOCAL ONLY."""

    doc: str
    index: int
    text: str
    tokens: list[str] = []  # cached for Jaccard retrieval


class RetrievedChunk(BaseModel):
    """A chunk selected for the current step, with its relevance score."""

    doc: str
    index: int
    text: str
    score: float


class StoredFile(BaseModel):
    """One persisted, encrypted file: its extracted text + cached chunks. The
    original bytes live alongside in a separate `<id>.bin.enc` blob (so a PDF or
    image can be previewed verbatim). LOCAL ONLY — encrypted at rest, never
    synced (CLAUDE.md §2.3). Reaches the core only as retrieved excerpts through
    the router."""

    id: str
    name: str
    content_type: str = ""
    text: str = ""
    n_chars: int = 0
    note: str = ""
    chunks: list[Chunk] = []


class StoredFileMeta(BaseModel):
    """List/display view of a stored file — no text or chunks. What the UI shows
    in a file list (and enough to request a preview)."""

    id: str
    name: str
    content_type: str = ""
    n_chars: int = 0
    note: str = ""

    @classmethod
    def of(cls, f: "StoredFile") -> "StoredFileMeta":
        return cls(
            id=f.id,
            name=f.name,
            content_type=f.content_type,
            n_chars=f.n_chars,
            note=f.note,
        )
