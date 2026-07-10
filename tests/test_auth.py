"""Auth + per-user isolation. The egress guard (autouse in conftest) does not
block these — JWKS is mocked, no real network. Skips cleanly if PyJWT/crypto
backend is unavailable."""
from __future__ import annotations

import time

import pytest
from cryptography.fernet import Fernet

from noir_agentic_demo import runner as runner_mod
from noir_agentic_demo.auth.config import AuthSettings
from noir_agentic_demo.auth.context import LOCAL_SESSION, AuthContext
from noir_agentic_demo.auth.session import Session, SessionCodec
from noir_agentic_demo.conversations.store import TurnRecord
from noir_agentic_demo.runner import UserSpace

jwt = pytest.importorskip("jwt")


# --------------------------------------------------------------- sessions
def test_session_round_trip():
    codec = SessionCodec(Fernet.generate_key(), ttl=3600)
    token = codec.issue(Session(sub="u1", email="a@b.com"))
    back = codec.read(token)
    assert back is not None and back.sub == "u1" and back.email == "a@b.com"


def test_session_rejects_tampered_and_foreign_tokens():
    codec = SessionCodec(Fernet.generate_key(), ttl=3600)
    assert codec.read("garbage") is None
    other = SessionCodec(Fernet.generate_key(), ttl=3600)
    token = other.issue(Session(sub="u1", email="a@b.com"))
    assert codec.read(token) is None  # signed by a different key


def test_session_expires():
    codec = SessionCodec(Fernet.generate_key(), ttl=1)
    token = codec.issue(Session(sub="u1", email="a@b.com"))
    time.sleep(2.1)  # exceed Fernet's 1-second timestamp granularity
    assert codec.read(token) is None


# --------------------------------------------------------- ID token verify
def _rsa_keypair():
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key, key.public_key()


def _make_verifier(monkeypatch, public_key):
    from noir_agentic_demo.auth.google import GoogleVerifier

    v = GoogleVerifier("client-123.apps.googleusercontent.com")

    class _Key:
        key = public_key

    monkeypatch.setattr(v._jwks, "get_signing_key_from_jwt", lambda _t: _Key())
    return v


def _token(private_key, **overrides):
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com",
        "aud": "client-123.apps.googleusercontent.com",
        "sub": "google-sub-abc",
        "email": "user@example.com",
        "iat": now,
        "exp": now + 3600,
    }
    claims.update(overrides)
    return jwt.encode(claims, private_key, algorithm="RS256")


def test_verify_valid_token(monkeypatch):
    priv, pub = _rsa_keypair()
    v = _make_verifier(monkeypatch, pub)
    ident = v.verify(_token(priv))
    assert ident.sub == "google-sub-abc" and ident.email == "user@example.com"


def test_verify_rejects_wrong_audience(monkeypatch):
    from noir_agentic_demo.auth.google import IdentityError

    priv, pub = _rsa_keypair()
    v = _make_verifier(monkeypatch, pub)
    with pytest.raises(IdentityError):
        v.verify(_token(priv, aud="someone-else"))


def test_verify_rejects_expired(monkeypatch):
    from noir_agentic_demo.auth.google import IdentityError

    priv, pub = _rsa_keypair()
    v = _make_verifier(monkeypatch, pub)
    with pytest.raises(IdentityError):
        v.verify(_token(priv, exp=int(time.time()) - 10))


# --------------------------------------------------- local (disabled) mode
class _FakeRequest:
    def __init__(self, cookies):
        self.cookies = cookies


def test_local_mode_returns_fixed_user():
    ctx = AuthContext(AuthSettings(enabled=False), Fernet.generate_key())
    assert ctx.current_user(_FakeRequest({})) == LOCAL_SESSION


def test_enabled_mode_requires_valid_cookie():
    from fastapi import HTTPException

    key = Fernet.generate_key()
    settings = AuthSettings(enabled=True, google_client_id="x")
    ctx = AuthContext(settings, key)
    with pytest.raises(HTTPException):
        ctx.current_user(_FakeRequest({}))  # no cookie -> 401
    # a valid cookie resolves
    token = SessionCodec(key, settings.session_ttl).issue(Session(sub="u9", email="e@x.com"))
    got = ctx.current_user(_FakeRequest({settings.cookie_name: token}))
    assert got.sub == "u9"


# ------------------------------------------------------- per-user isolation
def test_user_spaces_are_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(runner_mod, "CONVERSATIONS_ROOT", tmp_path / "conv")
    key = Fernet.generate_key()

    alice = UserSpace("alice", key)
    bob = UserSpace("bob", key)

    meta = alice.conversations.create("alice secret")
    alice.conversations.append(meta.id, TurnRecord(role="user", content="hello"))

    assert [m.id for m in alice.conversations.list()] == [meta.id]
    assert bob.conversations.list() == []  # bob cannot see alice's conversation
    # bob's store has no idea alice's conv_id exists
    with pytest.raises(FileNotFoundError):
        bob.conversations.append(meta.id, TurnRecord(role="user", content="intrude"))
