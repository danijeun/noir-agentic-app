"""Composite document source: merges a project's shared files with a single
conversation's own files into one retrieval pool.

ChatGPT-style hierarchy (CLAUDE.md §3 ingest, extended): a conversation inside a
project sees BOTH the project's files (shared across its chats) and the files
uploaded into that one conversation. Conversation files are slightly boosted so
a file the user just dropped into this chat outranks project context on a tie.

Duck-types the interface the loop controller already consumes
(`__len__`, `.retrieve(query, k)`, `.documents`) so loop/controller.py and
loop/context.py need no signature change."""
from __future__ import annotations

from noir_agentic_demo.documents.file_store import EncryptedFileStore
from noir_agentic_demo.documents.types import RetrievedChunk, StoredFileMeta

# Relevance multiplier applied to this-conversation files over project files.
CONVERSATION_BOOST = 1.25


class CompositeDocumentSource:
    """Read-only view over (optional) project files + conversation files."""

    def __init__(
        self,
        project: EncryptedFileStore | None,
        conversation: EncryptedFileStore | None,
        conversation_boost: float = CONVERSATION_BOOST,
    ) -> None:
        self._project = project
        self._conversation = conversation
        self._boost = conversation_boost

    def __len__(self) -> int:
        return (len(self._project) if self._project else 0) + (
            len(self._conversation) if self._conversation else 0
        )

    def retrieve(
        self, query: str, k: int = 6, aux_query: str = ""
    ) -> list[RetrievedChunk]:
        hits: list[RetrievedChunk] = []
        if self._project:
            hits.extend(
                self._project.retrieve(query, k=k, boost=1.0, aux_query=aux_query)
            )
        if self._conversation:
            hits.extend(
                self._conversation.retrieve(
                    query, k=k, boost=self._boost, aux_query=aux_query
                )
            )
        hits.sort(key=lambda r: r.score, reverse=True)
        return hits[:k]

    def all_chunks(self) -> list[RetrievedChunk]:
        """Every chunk (project files first, then conversation files), unscored.
        Backs the controller's small-corpus full include and its
        empty-retrieval fallback."""
        chunks: list[RetrievedChunk] = []
        if self._project:
            chunks.extend(self._project.all_chunks())
        if self._conversation:
            chunks.extend(self._conversation.all_chunks())
        return chunks

    @property
    def documents(self) -> list[StoredFileMeta]:
        docs: list[StoredFileMeta] = []
        if self._project:
            docs.extend(self._project.documents)
        if self._conversation:
            docs.extend(self._conversation.documents)
        return docs
