"""Persistent, Fernet-encrypted, retrievable file store.

The host-local home for uploaded files in the project/conversation hierarchy:
one instance per project, one per conversation. Generalizes the in-memory
`DocumentStore` (kept for offline tests) into something that survives a restart
and supports verbatim preview.

Each file is written as TWO encrypted blobs under the store root:
  <id>.bin.enc   — the ORIGINAL bytes (so a PDF/image previews verbatim)
  <id>.json.enc  — a StoredFile (name, content_type, extracted text, chunks)

Everything stays on the trusted host, encrypted at rest, never synced
(CLAUDE.md §2.3). Selected chunks become ordinary prompt context and reach the
core only as IND-protected embeddings through the router — never as raw egress.
Preview serves bytes straight from the local encrypted blob: no network."""
from __future__ import annotations

import logging
import mimetypes
import uuid
from pathlib import Path
from typing import Iterable

from cryptography.fernet import Fernet

from noir_agentic_demo.documents.chunk import chunk_document
from noir_agentic_demo.documents.extract import extract
from noir_agentic_demo.documents.types import (
    RetrievedChunk,
    StoredFile,
    StoredFileMeta,
)
from noir_agentic_demo.documents.rank import bm25_rank

log = logging.getLogger("noir.documents")


class EncryptedFileStore:
    """Per-scope (project or conversation) encrypted file store with Jaccard
    top-k retrieval over the cached chunks of all its files."""

    def __init__(self, root: Path | str, key: bytes) -> None:
        self._root = Path(root)
        self._fernet = Fernet(key)
        # Lazy in-memory index of StoredFiles, loaded from disk on first use.
        self._files: dict[str, StoredFile] | None = None
        # Files on disk that failed to decrypt/parse on load (rotated
        # NOIR_CONV_KEY, corruption). Surfaced to the UI so they never just
        # silently vanish from the list. Counts only, never content.
        self.unreadable = 0

    # ----------------------------------------------------------- paths/io
    def _meta_path(self, file_id: str) -> Path:
        return self._root / f"{file_id}.json.enc"

    def _bin_path(self, file_id: str) -> Path:
        return self._root / f"{file_id}.bin.enc"

    def _load(self) -> dict[str, StoredFile]:
        if self._files is None:
            files: dict[str, StoredFile] = {}
            failed = 0
            if self._root.is_dir():
                for path in self._root.glob("*.json.enc"):
                    try:
                        raw = self._fernet.decrypt(path.read_bytes())
                        f = StoredFile.model_validate_json(raw)
                    except Exception:
                        failed += 1  # rotated key / corruption — skip but COUNT
                        continue
                    files[f.id] = f
            if failed:
                # Counts + store path only, never content (CLAUDE.md §2.4).
                log.warning(
                    "%d encrypted file(s) under %s could not be decrypted — "
                    "was NOIR_CONV_KEY rotated?", failed, self._root,
                )
            self.unreadable = failed
            self._files = files
        return self._files

    # --------------------------------------------------------------- api
    def add(self, name: str, data: bytes, content_type: str = "") -> StoredFileMeta:
        """Ingest one file: extract -> chunk -> persist (encrypted) -> index.
        The original bytes are stored too, for verbatim preview."""
        self._root.mkdir(parents=True, exist_ok=True)
        doc = extract(name, data)
        ct = content_type or mimetypes.guess_type(name)[0] or "application/octet-stream"
        file_id = uuid.uuid4().hex
        stored = StoredFile(
            id=file_id,
            name=name,
            content_type=ct,
            text=doc.text,
            n_chars=doc.n_chars,
            note=doc.note,
            chunks=chunk_document(name, doc.text) if doc.text else [],
        )
        self._bin_path(file_id).write_bytes(self._fernet.encrypt(data))
        self._meta_path(file_id).write_bytes(
            self._fernet.encrypt(stored.model_dump_json().encode())
        )
        self._load()[file_id] = stored
        return StoredFileMeta.of(stored)

    def list(self) -> list[StoredFileMeta]:
        return [StoredFileMeta.of(f) for f in self._load().values()]

    def get(self, file_id: str) -> StoredFile | None:
        return self._load().get(file_id)

    def open_original(self, file_id: str) -> tuple[str, str, bytes] | None:
        """Return (name, content_type, original_bytes) for preview, decrypting
        the local blob. None if unknown. Nothing leaves the host."""
        f = self._load().get(file_id)
        if f is None or not self._bin_path(file_id).exists():
            return None
        data = self._fernet.decrypt(self._bin_path(file_id).read_bytes())
        return f.name, f.content_type, data

    def remove(self, file_id: str) -> bool:
        if self._load().pop(file_id, None) is None:
            return False
        self._meta_path(file_id).unlink(missing_ok=True)
        self._bin_path(file_id).unlink(missing_ok=True)
        return True

    def _chunks(self) -> Iterable[tuple[StoredFile, object]]:
        for f in self._load().values():
            for c in f.chunks:
                yield f, c

    def retrieve(
        self, query: str, k: int = 6, boost: float = 1.0, aux_query: str = ""
    ) -> list[RetrievedChunk]:
        """Top-k chunks across all files, by BM25 (+ light query expansion).
        `boost` scales the score (used to weight conversation files over project
        files in the composite source). Zero-score chunks are dropped.
        `aux_query` folds recent-conversation terms in at reduced weight."""
        chunks = [c for _f, c in self._chunks()]
        return [
            RetrievedChunk(doc=c.doc, index=c.index, text=c.text, score=score)
            for score, c in bm25_rank(chunks, query, k, boost=boost, aux_query=aux_query)
        ]

    def all_chunks(self) -> list[RetrievedChunk]:
        """Every chunk in file order, unscored. Backs the controller's
        small-corpus full include and its empty-retrieval fallback."""
        return [
            RetrievedChunk(doc=c.doc, index=c.index, text=c.text, score=0.0)
            for _f, c in self._chunks()
        ]

    @property
    def documents(self) -> list[StoredFileMeta]:
        return self.list()

    def __len__(self) -> int:
        return sum(len(f.chunks) for f in self._load().values())
