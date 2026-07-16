"""Lightweight, host-local hardening for the auth routes (P5).

Two cheap defenses, no new dependency and no new egress:

* `check_origin` — a CSRF guard. The bridge is same-origin (SPA served here) plus
  localhost in dev; a cross-site browser POST carries a foreign `Origin`, which we
  reject. A missing Origin (non-browser/local tooling, some same-origin requests)
  is allowed — the session cookie is `SameSite=lax`, so it would not ride a
  cross-site top-level POST anyway.
* `RateLimiter` — a per-client fixed-window counter to blunt credential
  brute-forcing. In-memory only (counts, never content — CLAUDE.md §2.4)."""
from __future__ import annotations

import os
import threading
import time
from collections import defaultdict
from urllib.parse import urlparse

from fastapi import HTTPException, Request

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def is_public_deployment() -> bool:
    """True when the bridge is fronted by a public origin (NOIR_PUBLIC_ORIGIN
    set) rather than a single-user localhost demo. Used to lock down flows that
    are only safe to self-serve on a trusted local box — notably the
    password-reset token disclosure (there is no email channel, so on a public
    deployment the token must NOT be handed back to an unauthenticated caller,
    or anyone who knows an email could take the account over)."""
    return bool(os.environ.get("NOIR_PUBLIC_ORIGIN", "").strip())


def allowed_origin_hosts() -> set[str]:
    """The hostnames a same-origin browser POST may carry. Always localhost (dev
    + same-box); extended by NOIR_PUBLIC_ORIGIN so the app works behind the URL
    Kai's proxy assigns. Accepts a comma-separated list of origins or bare
    hostnames. Without it set, behaviour is unchanged (localhost-only)."""
    hosts = set(LOCAL_HOSTS)
    raw = os.environ.get("NOIR_PUBLIC_ORIGIN", "")
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        host = (urlparse(item).hostname or item).lower()
        if host:
            hosts.add(host)
    return hosts


def check_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin is None:
        return  # no browser cross-site context to defend against
    if (urlparse(origin).hostname or "").lower() not in allowed_origin_hosts():
        raise HTTPException(403, "cross-origin request rejected")


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """Allow at most `max_attempts` per `window_s` seconds per client key."""

    def __init__(self, max_attempts: int, window_s: float) -> None:
        self._max = max_attempts
        self._window = window_s
        self._hits: dict[str, list[float]] = defaultdict(list)
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            recent = [t for t in self._hits[key] if now - t < self._window]
            if len(recent) >= self._max:
                raise HTTPException(429, "too many attempts, slow down")
            recent.append(now)
            self._hits[key] = recent

    def dependency(self, request: Request) -> None:
        self.check(_client_key(request))
