"""Host-local email/password identities (egress option A — no email is ever
sent). Credentials live in ONE Fernet-encrypted file on the trusted host, beside
the encrypted conversations; nothing is synced and no SMTP/egress is involved.

Passwords are hashed with stdlib scrypt (a memory-hard KDF) + a per-user random
salt — never stored or logged in plaintext (CLAUDE.md §2). Email verification and
password reset use opaque host-local tokens surfaced in the UI, not mailed out,
so the egress allowlist keystone is untouched.

The minted identity reuses the same `Session(sub, email)` shape as Google sign-in,
so every downstream per-user `UserSpace` partition works unchanged — a password
user is just another `sub`."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import uuid
from pathlib import Path

from cryptography.fernet import Fernet
from pydantic import BaseModel

# scrypt cost parameters (RFC 7914). n must be a power of two; these give a
# ~tens-of-ms hash on commodity hardware — strong for an at-rest demo store.
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_DKLEN = 32
_SALT_BYTES = 16

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PASSWORD_MIN = 8
RESET_TTL = 3600  # password-reset token lifetime (seconds)


class CredentialError(ValueError):
    """Raised for bad input or a failed credential check. The message is safe to
    surface to the client; it never contains a password."""


def hash_password(password: str) -> str:
    """Return an encoded `scrypt$<salt_hex>$<hash_hex>` string."""
    salt = os.urandom(_SALT_BYTES)
    dk = hashlib.scrypt(
        password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_DKLEN
    )
    return f"scrypt${salt.hex()}${dk.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, salt_hex, hash_hex = encoded.split("$")
        if scheme != "scrypt":
            return False
        dk = hashlib.scrypt(
            password.encode(),
            salt=bytes.fromhex(salt_hex),
            n=_SCRYPT_N,
            r=_SCRYPT_R,
            p=_SCRYPT_P,
            dklen=_DKLEN,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk.hex(), hash_hex)


def normalize_email(email: str) -> str:
    return email.strip().lower()


class LocalUser(BaseModel):
    sub: str
    email: str
    pw_hash: str
    verified: bool = False
    verify_token: str = ""
    reset_token: str | None = None
    reset_expires: float = 0.0


class LocalUserStore:
    """All password identities in one encrypted file: `{email: LocalUser}`.
    Reads decrypt the whole blob; writes re-encrypt it under a lock. Fine for a
    demo's user count; the encryption (not redaction) is the at-rest protection,
    matching the conversation store."""

    def __init__(self, path: Path | str, key: str | bytes) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._fernet = Fernet(key)
        self._lock = threading.Lock()
        self._users: dict[str, LocalUser] = self._load()

    # ----------------------------------------------------------- persistence
    def _load(self) -> dict[str, LocalUser]:
        if not self._path.exists():
            return {}
        try:
            raw = self._fernet.decrypt(self._path.read_bytes())
        except Exception:  # noqa: BLE001 — unreadable (e.g. rotated key): start empty
            return {}
        return {
            email: LocalUser.model_validate(rec)
            for email, rec in json.loads(raw).items()
        }

    def _persist(self) -> None:
        blob = json.dumps({e: u.model_dump() for e, u in self._users.items()}).encode()
        self._path.write_bytes(self._fernet.encrypt(blob))

    # --------------------------------------------------------------- lookups
    def get(self, email: str) -> LocalUser | None:
        return self._users.get(normalize_email(email))

    def get_by_sub(self, sub: str) -> LocalUser | None:
        return next((u for u in self._users.values() if u.sub == sub), None)

    # --------------------------------------------------------------- mutations
    def create(self, email: str, password: str) -> tuple[LocalUser, str]:
        """Create an unverified user and return (user, verify_token). The user is
        immediately usable (option A); verification is informational."""
        email = normalize_email(email)
        if not _EMAIL_RE.match(email):
            raise CredentialError("enter a valid email address")
        if len(password) < PASSWORD_MIN:
            raise CredentialError(f"password must be at least {PASSWORD_MIN} characters")
        with self._lock:
            if email in self._users:
                raise CredentialError("an account with that email already exists")
            token = secrets.token_urlsafe(24)
            user = LocalUser(
                sub=f"pw:{uuid.uuid4().hex}",
                email=email,
                pw_hash=hash_password(password),
                verify_token=token,
            )
            self._users[email] = user
            self._persist()
        return user, token

    def authenticate(self, email: str, password: str) -> LocalUser:
        user = self.get(email)
        # Always run a hash to keep timing roughly uniform whether or not the
        # email exists (avoids a trivial account-enumeration oracle).
        ok = verify_password(password, user.pw_hash) if user else verify_password(
            password, "scrypt$00$00"
        )
        if not user or not ok:
            raise CredentialError("incorrect email or password")
        return user

    def verify_email(self, token: str) -> LocalUser | None:
        if not token:
            return None
        with self._lock:
            for user in self._users.values():
                if user.verify_token and hmac.compare_digest(user.verify_token, token):
                    user.verified = True
                    user.verify_token = ""
                    self._persist()
                    return user
        return None

    def start_reset(self, email: str) -> str | None:
        """Issue a reset token (host-local; shown in the UI, never emailed).
        Returns None if the email is unknown so the caller can stay quiet."""
        with self._lock:
            user = self.get(email)
            if user is None:
                return None
            user.reset_token = secrets.token_urlsafe(24)
            user.reset_expires = time.time() + RESET_TTL
            self._persist()
            return user.reset_token

    def reset(self, token: str, new_password: str) -> LocalUser:
        if len(new_password) < PASSWORD_MIN:
            raise CredentialError(f"password must be at least {PASSWORD_MIN} characters")
        with self._lock:
            for user in self._users.values():
                if (
                    user.reset_token
                    and hmac.compare_digest(user.reset_token, token)
                    and time.time() <= user.reset_expires
                ):
                    user.pw_hash = hash_password(new_password)
                    user.reset_token = None
                    user.reset_expires = 0.0
                    self._persist()
                    return user
        raise CredentialError("invalid or expired reset token")

    def change_password(self, sub: str, old_password: str, new_password: str) -> None:
        if len(new_password) < PASSWORD_MIN:
            raise CredentialError(f"password must be at least {PASSWORD_MIN} characters")
        with self._lock:
            user = self.get_by_sub(sub)
            if user is None or not verify_password(old_password, user.pw_hash):
                raise CredentialError("current password is incorrect")
            user.pw_hash = hash_password(new_password)
            self._persist()

    def delete(self, sub: str) -> bool:
        with self._lock:
            email = next((e for e, u in self._users.items() if u.sub == sub), None)
            if email is None:
                return False
            del self._users[email]
            self._persist()
            return True
