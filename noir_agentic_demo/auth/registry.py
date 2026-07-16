"""Per-user session-generation registry — the revocation backbone.

A session cookie is a stateless, self-contained Fernet blob (see session.py), so
it stays valid until its TTL no matter what happens server-side. That is wrong
for security events: a password change, a password reset, or account deletion
must kill every outstanding session for that user *immediately*, and a stolen
cookie must not outlive them.

This registry gives each user (`sub`) an integer generation. Every issued token
carries the generation current at issue time; `current_user` rejects a token
whose generation is stale. To revoke ALL of a user's sessions we simply `bump`
their generation — old tokens no longer match. This is deliberately all-or-
nothing ("log out everywhere"), which is exactly the semantics wanted for
password change / reset / delete.

State is tiny (`{sub: int}`), encrypted at rest with the session key beside the
other auth stores, and cached in memory (single-worker process — CLAUDE.md §7).
Unknown subs default to generation 0, so tokens minted before this existed (and
Google users who never triggered a revocation) keep working until their first
revocation event."""
from __future__ import annotations

import json
import threading
from pathlib import Path

from cryptography.fernet import Fernet


class SessionRegistry:
    """Maps `sub -> generation`. In-memory when `path` is None (tests/local),
    encrypted-on-disk otherwise. All access is lock-guarded; the process is
    single-worker so this in-memory copy is authoritative."""

    def __init__(self, key: str | bytes, path: Path | str | None = None) -> None:
        self._fernet = Fernet(key)
        self._path = Path(path) if path else None
        self._lock = threading.Lock()
        self._gen: dict[str, int] = self._load()

    def _load(self) -> dict[str, int]:
        if self._path is None or not self._path.exists():
            return {}
        try:
            raw = self._fernet.decrypt(self._path.read_bytes())
            return {str(k): int(v) for k, v in json.loads(raw).items()}
        except Exception:  # noqa: BLE001 — unreadable (rotated key): start clean
            return {}

    def _persist(self) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        blob = json.dumps(self._gen).encode()
        self._path.write_bytes(self._fernet.encrypt(blob))

    def generation(self, sub: str) -> int:
        """The current generation for `sub` (0 if never revoked)."""
        with self._lock:
            return self._gen.get(sub, 0)

    def bump(self, sub: str) -> int:
        """Invalidate every outstanding session for `sub` and return the new
        generation. Idempotent per call — each bump strictly increments."""
        with self._lock:
            nxt = self._gen.get(sub, 0) + 1
            self._gen[sub] = nxt
            self._persist()
            return nxt

    def forget(self, sub: str) -> None:
        """Drop a user's row entirely (used on account deletion, after the final
        bump has already invalidated their live tokens)."""
        with self._lock:
            if self._gen.pop(sub, None) is not None:
                self._persist()
