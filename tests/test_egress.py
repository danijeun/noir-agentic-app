"""Privacy keystone (CLAUDE.md §7): the only outbound destinations are the
router base URL and the Brave endpoint. Anything else fails the suite."""
from __future__ import annotations

import pathlib
import socket

import pytest

from noir_agentic_demo import egress

PKG = pathlib.Path(__file__).resolve().parents[1] / "noir_agentic_demo"

# Hosts that must never be hardcoded anywhere. The Google JWKS host
# (egress.GOOGLE_JWKS_HOST) is a deliberate, auth-only egress and is therefore
# allowed to appear ONLY inside the auth/ package (see test below).
FORBIDDEN_PATTERNS = [
    "api.openai.com",
    "api.anthropic.com",
]

AUTH_ONLY_PATTERNS = ["googleapis.com"]


def test_guard_blocks_disallowed_host():
    with pytest.raises(egress.EgressViolation):
        socket.getaddrinfo("example.com", 443)


def test_guard_allows_localhost():
    socket.getaddrinfo("127.0.0.1", 80)


def test_brave_blocked_without_marker():
    with pytest.raises(egress.EgressViolation):
        socket.getaddrinfo(egress.BRAVE_HOST, 443)


@pytest.mark.allow_brave
def test_brave_allowed_with_marker():
    # getaddrinfo proceeds past the guard (real DNS may fail offline — that's fine)
    try:
        socket.getaddrinfo(egress.BRAVE_HOST, 443)
    except socket.gaierror:
        pass


def test_google_jwks_blocked_by_default():
    # The auth-only JWKS host is NOT in the base allowlist; it must be added
    # explicitly (Runner does so only when NOIR_AUTH_ENABLED is true).
    with pytest.raises(egress.EgressViolation):
        socket.getaddrinfo(egress.GOOGLE_JWKS_HOST, 443)


def test_google_jwks_allowed_when_added():
    with egress.guard({egress.GOOGLE_JWKS_HOST}):
        try:
            socket.getaddrinfo(egress.GOOGLE_JWKS_HOST, 443)
        except socket.gaierror:
            pass  # real DNS may fail offline — the guard let it through


def test_static_no_forbidden_endpoints():
    for path in PKG.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for pattern in FORBIDDEN_PATTERNS:
            assert pattern not in text, f"{path}: forbidden endpoint {pattern!r}"
        # Auth-only endpoints may appear only inside auth/ or egress.py (the
        # allowlist's definition home).
        if "auth" not in path.parts and path.name != "egress.py":
            for pattern in AUTH_ONLY_PATTERNS:
                assert pattern not in text, (
                    f"{path}: auth-only endpoint {pattern!r} outside auth/"
                )


def test_httpx_clients_confined():
    # raw httpx usage only inside model_client/ and tools/
    allowed_dirs = {"model_client", "tools"}
    for path in PKG.rglob("*.py"):
        if path.parent.name in allowed_dirs:
            continue
        text = path.read_text(encoding="utf-8")
        assert "httpx.get(" not in text and "httpx.Client(" not in text, (
            f"{path}: raw httpx outside model_client/ or tools/"
        )
