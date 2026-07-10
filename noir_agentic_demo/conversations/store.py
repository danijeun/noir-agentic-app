"""Host-local conversation store: one Fernet-encrypted JSONL file per
conversation (CLAUDE.md §2.3 — agent state stays local, encrypted at rest,
never synced). Line 1 holds the conversation metadata; each later line is one
appended turn. There is NO redaction: turns must be replayable verbatim into
the loop context — encryption is the protection."""
from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Literal

from cryptography.fernet import Fernet
from pydantic import BaseModel

from noir_agentic_demo.documents.types import StoredFileMeta
from noir_agentic_demo.loop.types import DocChunkRef, StepTrace

TITLE_MAX = 60


class TurnRecord(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    traces: list[StepTrace] = []
    doc_chunks: list[DocChunkRef] = []
    # Files attached to this (user) turn — display metadata only, so the chat
    # can render ChatGPT-style file chips inline and persist them across reloads.
    # The bytes live in the host-local encrypted file store; this is just enough
    # to list + request a preview. Defaults empty so pre-existing encrypted turns
    # (written before this field) still decode.
    files: list[StoredFileMeta] = []
    meta: str = ""
    ts: float = 0.0


class ConversationMeta(BaseModel):
    id: str
    title: str
    created: float
    updated: float
    # Owning project, or None for an "unfiled" chat. Defaults to None so old
    # encrypted metadata lines (written before projects existed) still decode.
    project_id: str | None = None


class SearchHit(BaseModel):
    meta: ConversationMeta
    # A short window of text around the first match, for a ChatGPT-style preview.
    # Empty when the only match is in the title.
    snippet: str = ""
    matched_in: Literal["title", "content"]


# Half-width (in characters) of the snippet window taken around a content match.
SNIPPET_RADIUS = 60


class ConversationStore:
    def __init__(self, root: Path | str, key: str | bytes) -> None:
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)
        self._fernet = Fernet(key)

    def _path(self, conv_id: str) -> Path:
        return self._root / f"{conv_id}.jsonl.enc"

    def _encrypt(self, model: BaseModel) -> bytes:
        return self._fernet.encrypt(model.model_dump_json().encode()) + b"\n"

    def create(self, title: str, project_id: str | None = None) -> ConversationMeta:
        now = time.time()
        meta = ConversationMeta(
            id=uuid.uuid4().hex,
            title=title[:TITLE_MAX],
            created=now,
            updated=now,
            project_id=project_id,
        )
        self._path(meta.id).write_bytes(self._encrypt(meta))
        return meta

    def append(self, conv_id: str, record: TurnRecord) -> None:
        path = self._path(conv_id)
        if not path.exists():
            raise FileNotFoundError(f"no conversation {conv_id}")
        record.ts = record.ts or time.time()
        with path.open("ab") as f:
            f.write(self._encrypt(record))

    def _lines(self, conv_id: str) -> list[bytes]:
        return [
            self._fernet.decrypt(line)
            for line in self._path(conv_id).read_bytes().splitlines()
            if line
        ]

    def load(self, conv_id: str) -> list[TurnRecord]:
        return [TurnRecord.model_validate_json(raw) for raw in self._lines(conv_id)[1:]]

    def meta(self, conv_id: str) -> ConversationMeta:
        first = self._fernet.decrypt(
            self._path(conv_id).read_bytes().split(b"\n", 1)[0]
        )
        return ConversationMeta.model_validate_json(first)

    def list(
        self, project_id: str | None = None, unfiled: bool = False
    ) -> list[ConversationMeta]:
        """All conversations newest-first. `project_id` filters to one project;
        `unfiled=True` returns only conversations with no project. With neither,
        returns everything."""
        metas = []
        for path in self._root.glob("*.jsonl.enc"):
            conv_id = path.name.removesuffix(".jsonl.enc")
            try:
                lines = self._lines(conv_id)
                m = ConversationMeta.model_validate_json(lines[0])
            except Exception:
                continue  # unreadable file (e.g. rotated key) — skip, don't crash
            if project_id is not None and m.project_id != project_id:
                continue
            if unfiled and m.project_id is not None:
                continue
            # filesystem mtime is unreliable on NTFS/WSL2 — order by record ts
            if len(lines) > 1:
                m.updated = TurnRecord.model_validate_json(lines[-1]).ts
            metas.append(m)
        return sorted(metas, key=lambda m: m.updated, reverse=True)

    def search(
        self,
        query: str,
        project_id: str | None = None,
        unfiled: bool = False,
    ) -> list[SearchHit]:
        """Full-text search over conversation titles AND message content
        (ChatGPT-style). Host-local: decrypts each conversation in place and
        scans it — nothing leaves the trusted host. Case-insensitive substring
        match. Returns hits newest-first; a content match carries a snippet
        window around the first occurrence, a title-only match carries none.

        `project_id` / `unfiled` scope the search exactly like `list()`."""
        needle = query.strip().lower()
        if not needle:
            return []

        hits: list[SearchHit] = []
        for path in self._root.glob("*.jsonl.enc"):
            conv_id = path.name.removesuffix(".jsonl.enc")
            try:
                lines = self._lines(conv_id)
                m = ConversationMeta.model_validate_json(lines[0])
            except Exception:
                continue  # unreadable file (e.g. rotated key) — skip, don't crash
            if project_id is not None and m.project_id != project_id:
                continue
            if unfiled and m.project_id is not None:
                continue

            turns = [TurnRecord.model_validate_json(raw) for raw in lines[1:]]
            if turns:
                m.updated = turns[-1].ts

            if needle in m.title.lower():
                hits.append(SearchHit(meta=m, matched_in="title"))
                continue

            snippet = ""
            for turn in turns:
                idx = turn.content.lower().find(needle)
                if idx != -1:
                    snippet = self._snippet(turn.content, idx, len(needle))
                    break
            if snippet:
                hits.append(SearchHit(meta=m, snippet=snippet, matched_in="content"))

        return sorted(hits, key=lambda h: h.meta.updated, reverse=True)

    @staticmethod
    def _snippet(text: str, idx: int, match_len: int) -> str:
        start = max(0, idx - SNIPPET_RADIUS)
        end = min(len(text), idx + match_len + SNIPPET_RADIUS)
        window = text[start:end].strip()
        if start > 0:
            window = "…" + window
        if end < len(text):
            window = window + "…"
        return window

    def set_project(self, conv_id: str, project_id: str | None) -> ConversationMeta:
        """Move a conversation into (or out of, with None) a project by rewriting
        its metadata line. Turn lines are untouched."""
        path = self._path(conv_id)
        if not path.exists():
            raise FileNotFoundError(f"no conversation {conv_id}")
        raw_lines = [line for line in path.read_bytes().splitlines() if line]
        meta = ConversationMeta.model_validate_json(self._fernet.decrypt(raw_lines[0]))
        meta.project_id = project_id
        self._rewrite_meta(path, meta, raw_lines[1:])
        return meta

    def rename(self, conv_id: str, title: str) -> ConversationMeta:
        path = self._path(conv_id)
        if not path.exists():
            raise FileNotFoundError(f"no conversation {conv_id}")
        raw_lines = [line for line in path.read_bytes().splitlines() if line]
        meta = ConversationMeta.model_validate_json(self._fernet.decrypt(raw_lines[0]))
        meta.title = title[:TITLE_MAX] or meta.title
        self._rewrite_meta(path, meta, raw_lines[1:])
        return meta

    def _rewrite_meta(
        self, path: Path, meta: ConversationMeta, turn_lines: list[bytes]
    ) -> None:
        new_meta = self._encrypt(meta).rstrip(b"\n")
        path.write_bytes(b"\n".join([new_meta, *turn_lines]) + b"\n")

    def delete(self, conv_id: str) -> None:
        self._path(conv_id).unlink(missing_ok=True)

    def truncate(self, conv_id: str, keep: int) -> None:
        """Drop all turns after the first `keep` (the metadata line is always
        kept). Used by edit-resend and regenerate: rewinding the conversation to
        a prior point so the model re-answers from there. `keep` is clamped to
        the available turn count; a negative value is treated as 0."""
        path = self._path(conv_id)
        if not path.exists():
            raise FileNotFoundError(f"no conversation {conv_id}")
        raw_lines = [line for line in path.read_bytes().splitlines() if line]
        meta_line, turn_lines = raw_lines[0], raw_lines[1:]
        kept = turn_lines[: max(0, keep)]
        path.write_bytes(b"\n".join([meta_line, *kept]) + b"\n")
