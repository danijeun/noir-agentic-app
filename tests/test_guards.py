"""Auth-route hardening: CSRF origin check + credential rate limiting (P5).
Host-local, no network — the egress guard is untouched."""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from noir_agentic_demo.api.guards import (
    RateLimiter,
    check_origin,
    is_public_deployment,
)


class _Req:
    def __init__(self, headers=None, client_host="1.2.3.4"):
        self.headers = headers or {}

        class _C:
            host = client_host

        self.client = _C()


def test_origin_allows_missing_and_localhost():
    check_origin(_Req())  # no Origin header -> allowed
    check_origin(_Req({"origin": "http://localhost:8000"}))
    check_origin(_Req({"origin": "http://127.0.0.1:5173"}))


def test_origin_rejects_foreign():
    with pytest.raises(HTTPException) as e:
        check_origin(_Req({"origin": "https://evil.example.com"}))
    assert e.value.status_code == 403


def test_rate_limiter_blocks_after_max():
    rl = RateLimiter(max_attempts=3, window_s=60.0)
    for _ in range(3):
        rl.check("k")
    with pytest.raises(HTTPException) as e:
        rl.check("k")
    assert e.value.status_code == 429
    # a different client key is unaffected
    rl.check("other")


def test_rate_limiter_is_per_key():
    rl = RateLimiter(max_attempts=1, window_s=60.0)
    rl.check("a")
    rl.check("b")
    with pytest.raises(HTTPException):
        rl.check("a")


def test_is_public_deployment_tracks_env(monkeypatch):
    monkeypatch.delenv("NOIR_PUBLIC_ORIGIN", raising=False)
    assert is_public_deployment() is False
    monkeypatch.setenv("NOIR_PUBLIC_ORIGIN", "   ")  # blank/whitespace -> local
    assert is_public_deployment() is False
    monkeypatch.setenv("NOIR_PUBLIC_ORIGIN", "https://noir.example.com")
    assert is_public_deployment() is True
