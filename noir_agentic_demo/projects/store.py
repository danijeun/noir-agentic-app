"""Host-local, Fernet-encrypted project store.

A project is a ChatGPT-style container: a name and a shared set of files. Each
project's metadata is one encrypted file; its files live in a per-project
EncryptedFileStore. All host-local, encrypted at rest, never synced
(CLAUDE.md §2.3).

Note: projects created before 2026-08-12 also carried a free-text `instructions`
field folded into the system prompt. That feature was removed; Pydantic ignores
the leftover key, so old metadata still loads and the value is dropped on the
next write.

Conversations reference a project by id (ConversationMeta.project_id); this store
owns only the project metadata + files, not the conversations themselves."""
from __future__ import annotations

import time
import uuid
from pathlib import Path

from pydantic import BaseModel

from noir_agentic_demo.documents.file_store import EncryptedFileStore

NAME_MAX = 120


class ProjectMeta(BaseModel):
    id: str
    name: str
    created: float
    updated: float


class ProjectStore:
    def __init__(self, root: Path | str, key: bytes) -> None:
        self._root = Path(root)
        self._key = key
        self._files: dict[str, EncryptedFileStore] = {}

    def _meta_path(self, project_id: str) -> Path:
        return self._root / project_id / "meta.json.enc"

    def _write_meta(self, meta: ProjectMeta) -> None:
        from cryptography.fernet import Fernet

        path = self._meta_path(meta.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(Fernet(self._key).encrypt(meta.model_dump_json().encode()))

    def create(self, name: str) -> ProjectMeta:
        now = time.time()
        meta = ProjectMeta(
            id=uuid.uuid4().hex,
            name=name[:NAME_MAX] or "Untitled project",
            created=now,
            updated=now,
        )
        self._write_meta(meta)
        return meta

    def get(self, project_id: str) -> ProjectMeta | None:
        from cryptography.fernet import Fernet

        path = self._meta_path(project_id)
        if not path.exists():
            return None
        try:
            raw = Fernet(self._key).decrypt(path.read_bytes())
            return ProjectMeta.model_validate_json(raw)
        except Exception:
            return None

    def list(self) -> list[ProjectMeta]:
        if not self._root.is_dir():
            return []
        metas = [
            m
            for d in self._root.iterdir()
            if d.is_dir() and (m := self.get(d.name)) is not None
        ]
        return sorted(metas, key=lambda m: m.updated, reverse=True)

    def update(self, project_id: str, name: str | None = None) -> ProjectMeta:
        meta = self.get(project_id)
        if meta is None:
            raise FileNotFoundError(f"no project {project_id}")
        if name is not None:
            meta.name = name[:NAME_MAX] or meta.name
        meta.updated = time.time()
        self._write_meta(meta)
        return meta

    def delete(self, project_id: str) -> None:
        import shutil

        self._files.pop(project_id, None)
        shutil.rmtree(self._root / project_id, ignore_errors=True)

    def files(self, project_id: str) -> EncryptedFileStore:
        store = self._files.get(project_id)
        if store is None:
            store = EncryptedFileStore(self._root / project_id / "files", self._key)
            self._files[project_id] = store
        return store
