"""Host-local document-chunk index with Jaccard top-k retrieval.

Uses the shared non-parametric retrieval helpers (memory.store) over document
chunks. Everything stays in memory on the trusted host; nothing is embedded in
a cloud vector store and nothing is synced (CLAUDE.md §2.3).
Selected chunks become ordinary prompt context and go to the core only as
IND-protected embeddings through the router — never as raw text egress."""
from __future__ import annotations

from noir_agentic_demo.documents.chunk import chunk_document
from noir_agentic_demo.documents.extract import extract
from noir_agentic_demo.documents.rank import bm25_rank
from noir_agentic_demo.documents.types import Chunk, ExtractedDoc, RetrievedChunk


class DocumentStore:
    """Per-session store of uploaded documents and their chunks."""

    def __init__(self) -> None:
        self._docs: list[ExtractedDoc] = []
        self._chunks: list[Chunk] = []

    def add(self, name: str, data: bytes) -> ExtractedDoc:
        """Ingest one file: extract -> chunk -> index. Returns the extraction
        result (with any `note`) so the UI can report what happened."""
        doc = extract(name, data)
        self._docs.append(doc)
        if doc.text:
            self._chunks.extend(chunk_document(doc.name, doc.text))
        return doc

    def retrieve(
        self, query: str, k: int = 6, aux_query: str = ""
    ) -> list[RetrievedChunk]:
        """Top-k chunks most relevant to the query, across all documents, by
        BM25 with light query expansion. Zero-score chunks are dropped so an
        unrelated upload contributes nothing to the prompt. `aux_query` folds
        recent-conversation terms in at reduced weight (see rank.py)."""
        return [
            RetrievedChunk(doc=c.doc, index=c.index, text=c.text, score=score)
            for score, c in bm25_rank(self._chunks, query, k, aux_query=aux_query)
        ]

    def all_chunks(self) -> list[RetrievedChunk]:
        """Every chunk in document order, unscored. Backs the controller's
        small-corpus full include and its empty-retrieval fallback — a generic
        query ("summarize this file") shares no terms with the document, so
        BM25 alone would silently return nothing."""
        return [
            RetrievedChunk(doc=c.doc, index=c.index, text=c.text, score=0.0)
            for c in self._chunks
        ]

    @property
    def documents(self) -> list[ExtractedDoc]:
        return list(self._docs)

    def remove(self, name: str) -> bool:
        """Evict a document and all its chunks from the index. Returns whether
        anything matched. Host-local only — frees the upload from the prompt
        retrieval pool."""
        before = len(self._docs)
        self._docs = [d for d in self._docs if d.name != name]
        if len(self._docs) == before:
            return False
        self._chunks = [c for c in self._chunks if c.doc != name]
        return True

    def __len__(self) -> int:
        return len(self._chunks)
