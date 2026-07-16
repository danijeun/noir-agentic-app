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


# ------------------------------------------ password-reset token disclosure
def test_forgot_withholds_reset_token_on_public_deployment(monkeypatch):
    """The reset token is an account-takeover oracle on a public deployment
    (there is no email channel), so it must NOT be returned to an unauthenticated
    caller there — only on a local demo."""
    # Force the offline stub app BEFORE importing the server module (which builds
    # a Runner at import) so this test never wires up a live router-backed client
    # and never pollutes the module-scoped stub other server tests share.
    monkeypatch.setenv("NOIR_BACKEND", "stub")
    monkeypatch.setenv("NOIR_AUTH_ENABLED", "0")
    from noir_agentic_demo.api import server

    monkeypatch.setattr(server.auth, "start_password_reset", lambda _e: "secret-token")

    # Local demo: token is surfaced for the UI to display.
    monkeypatch.setattr(server, "is_public_deployment", lambda: False)
    local = server.auth_forgot(server.EmailRequest(email="a@b.com"))
    assert local == {"ok": True, "reset_token": "secret-token"}

    # Public deployment: acknowledged but the token never leaves the host.
    monkeypatch.setattr(server, "is_public_deployment", lambda: True)
    public = server.auth_forgot(server.EmailRequest(email="a@b.com"))
    assert public == {"ok": True}
    assert "reset_token" not in public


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


# --------------------------------------------------- session revocation (#2)
def _pw_ctx(tmp_path):
    """A password-enabled AuthContext with a disk-backed registry."""
    from noir_agentic_demo.auth.local import LocalUserStore
    from noir_agentic_demo.auth.registry import SessionRegistry

    key = Fernet.generate_key()
    settings = AuthSettings(enabled=True)
    users = LocalUserStore(tmp_path / "users.json.enc", key)
    registry = SessionRegistry(key, tmp_path / "sessions.json.enc")
    return AuthContext(settings, key, user_store=users, registry=registry), settings


class _RespStub:
    """Captures Set-Cookie so we can replay the token as a request cookie."""

    def __init__(self):
        self.cookie = None

    def set_cookie(self, name, value, **_kw):
        self.cookie = (name, value)

    def delete_cookie(self, *_a, **_kw):
        pass


def test_password_change_revokes_existing_sessions(tmp_path):
    from fastapi import HTTPException

    ctx, settings = _pw_ctx(tmp_path)
    resp = _RespStub()
    session, _ = ctx.sign_up("u@x.com", "password123", resp)
    token = resp.cookie[1]
    req = _FakeRequest({settings.cookie_name: token})

    # Cookie works before the change.
    assert ctx.current_user(req).sub == session.sub

    # Changing the password must invalidate the already-issued cookie.
    ctx.change_password(session.sub, "password123", "newpassword456")
    with pytest.raises(HTTPException) as e:
        ctx.current_user(req)
    assert e.value.status_code == 401


def test_logout_revokes_the_cookie_server_side(tmp_path):
    from fastapi import HTTPException

    ctx, settings = _pw_ctx(tmp_path)
    resp = _RespStub()
    session, _ = ctx.sign_up("u@x.com", "password123", resp)
    token = resp.cookie[1]
    req = _FakeRequest({settings.cookie_name: token})
    assert ctx.current_user(req).sub == session.sub

    ctx.sign_out(_RespStub(), sub=session.sub)  # revoke server-side
    with pytest.raises(HTTPException):
        ctx.current_user(req)  # a copied cookie can no longer be replayed


def test_reset_revokes_existing_sessions(tmp_path):
    from fastapi import HTTPException

    ctx, settings = _pw_ctx(tmp_path)
    resp = _RespStub()
    session, _ = ctx.sign_up("u@x.com", "password123", resp)
    old_token = resp.cookie[1]

    # A password reset (attacker path) revokes the prior holder's token.
    reset_token = ctx.start_password_reset("u@x.com")
    ctx.reset_password(reset_token, "brandnew789")
    req = _FakeRequest({settings.cookie_name: old_token})
    with pytest.raises(HTTPException):
        ctx.current_user(req)
    assert ctx._sessions.generation(session.sub) >= 1


def test_registry_generation_persists_to_disk(tmp_path):
    """A bumped generation must survive a process restart, or a server bounce
    would silently un-revoke every session."""
    from noir_agentic_demo.auth.registry import SessionRegistry

    key = Fernet.generate_key()
    path = tmp_path / "sessions.json.enc"
    reg = SessionRegistry(key, path)
    reg.bump("sub-1")
    reg.bump("sub-1")
    assert reg.generation("sub-1") == 2

    # Fresh instance over the same encrypted file sees the persisted value.
    assert SessionRegistry(key, path).generation("sub-1") == 2
