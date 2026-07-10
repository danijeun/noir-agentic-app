"""Egress guard — runtime + test-time socket allowlist (CLAUDE.md §7).
Only the router host and the Brave search endpoint may ever be reached.
Installed autouse in tests; installable at demo startup for runtime enforcement."""
from __future__ import annotations

import socket
from contextlib import contextmanager
from typing import Iterator

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
BRAVE_HOST = "api.search.brave.com"
# Auth-only egress (CLAUDE.md §2): the server fetches Google's PUBLIC signing
# keys to verify ID tokens. Public keys in, nothing out — no prompt or
# conversation content is ever sent to Google. Browser↔Google traffic (the
# login redirect) happens in the user's browser and is not governed by this
# process-level guard.
GOOGLE_JWKS_HOST = "www.googleapis.com"
# Google's OAuth token endpoint: the backend exchanges the authorization code
# (confidential Web client + PKCE) here. Carries only the auth code + secret,
# never prompt/conversation content.
GOOGLE_TOKEN_HOST = "oauth2.googleapis.com"


class EgressViolation(RuntimeError):
    def __init__(self, host: str) -> None:
        super().__init__(f"blocked outbound connection to disallowed host: {host}")
        self.host = host


_original_getaddrinfo = socket.getaddrinfo


def install(allowed_hosts: set[str]) -> None:
    allowed = {h.lower() for h in allowed_hosts} | LOCAL_HOSTS

    def guarded_getaddrinfo(host, *args, **kwargs):  # noqa: ANN001
        name = str(host).lower()
        if name not in allowed:
            raise EgressViolation(name)
        return _original_getaddrinfo(host, *args, **kwargs)

    socket.getaddrinfo = guarded_getaddrinfo


def uninstall() -> None:
    socket.getaddrinfo = _original_getaddrinfo


@contextmanager
def guard(allowed_hosts: set[str]) -> Iterator[None]:
    install(allowed_hosts)
    try:
        yield
    finally:
        uninstall()
