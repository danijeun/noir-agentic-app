"""Host-local email/password identities (egress option A). No network: the
autouse egress guard is never tripped because nothing here leaves the host."""
from __future__ import annotations

import time

import pytest
from cryptography.fernet import Fernet

from noir_agentic_demo.auth.local import (
    CredentialError,
    LocalUserStore,
    hash_password,
    verify_password,
)


def make_store(tmp_path):
    return LocalUserStore(tmp_path / "auth" / "users.json.enc", Fernet.generate_key())


def test_password_hash_roundtrip_and_uniqueness():
    h1 = hash_password("correct horse")
    h2 = hash_password("correct horse")
    assert h1 != h2  # random per-user salt
    assert verify_password("correct horse", h1)
    assert not verify_password("wrong", h1)
    assert h1.startswith("scrypt$") and "correct horse" not in h1


def test_create_and_authenticate(tmp_path):
    store = make_store(tmp_path)
    user, token = store.create("Alice@Example.com", "hunter2pass")
    assert user.email == "alice@example.com"  # normalized
    assert user.sub.startswith("pw:") and not user.verified and token
    got = store.authenticate("alice@example.com", "hunter2pass")
    assert got.sub == user.sub


def test_create_rejects_bad_input_and_duplicates(tmp_path):
    store = make_store(tmp_path)
    with pytest.raises(CredentialError):
        store.create("not-an-email", "longenough")
    with pytest.raises(CredentialError):
        store.create("a@b.com", "short")
    store.create("a@b.com", "longenough")
    with pytest.raises(CredentialError):
        store.create("A@B.com", "anotherlong")  # duplicate (case-insensitive)


def test_authenticate_wrong_password_and_unknown_email(tmp_path):
    store = make_store(tmp_path)
    store.create("a@b.com", "longenough")
    with pytest.raises(CredentialError):
        store.authenticate("a@b.com", "nope")
    with pytest.raises(CredentialError):
        store.authenticate("ghost@b.com", "whatever")


def test_verify_email_consumes_token(tmp_path):
    store = make_store(tmp_path)
    _, token = store.create("a@b.com", "longenough")
    assert store.verify_email(token).verified is True
    assert store.get("a@b.com").verify_token == ""
    assert store.verify_email(token) is None  # already consumed
    assert store.verify_email("bogus") is None


def test_password_reset_flow(tmp_path):
    store = make_store(tmp_path)
    store.create("a@b.com", "oldpassword")
    token = store.start_reset("a@b.com")
    assert token
    store.reset(token, "newpassword")
    assert store.authenticate("a@b.com", "newpassword")
    with pytest.raises(CredentialError):
        store.authenticate("a@b.com", "oldpassword")
    with pytest.raises(CredentialError):
        store.reset(token, "anotherpass")  # token consumed


def test_reset_unknown_email_is_silent(tmp_path):
    assert make_store(tmp_path).start_reset("ghost@b.com") is None


def test_reset_token_expiry(tmp_path):
    store = make_store(tmp_path)
    store.create("a@b.com", "oldpassword")
    token = store.start_reset("a@b.com")
    user = store.get("a@b.com")
    user.reset_expires = time.time() - 1  # force-expire
    with pytest.raises(CredentialError):
        store.reset(token, "newpassword")


def test_change_password_requires_old(tmp_path):
    store = make_store(tmp_path)
    user, _ = store.create("a@b.com", "oldpassword")
    with pytest.raises(CredentialError):
        store.change_password(user.sub, "wrong", "newpassword")
    store.change_password(user.sub, "oldpassword", "newpassword")
    assert store.authenticate("a@b.com", "newpassword")


def test_delete_user(tmp_path):
    store = make_store(tmp_path)
    user, _ = store.create("a@b.com", "longenough")
    assert store.delete(user.sub) is True
    assert store.get("a@b.com") is None
    assert store.delete(user.sub) is False


def test_persisted_and_encrypted_at_rest(tmp_path):
    key = Fernet.generate_key()
    path = tmp_path / "auth" / "users.json.enc"
    store = LocalUserStore(path, key)
    store.create("sentinel@example.com", "secretpassword")
    raw = path.read_bytes()
    assert b"sentinel@example.com" not in raw
    assert b"secretpassword" not in raw
    # reload from disk under the same key
    reloaded = LocalUserStore(path, key)
    assert reloaded.authenticate("sentinel@example.com", "secretpassword")
