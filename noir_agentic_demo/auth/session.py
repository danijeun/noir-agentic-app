"""Host-local session tokens. After a Google ID token is verified we mint our
OWN session: a Fernet-encrypted JSON blob with a built-in TTL. The cookie is
opaque to the browser and never leaves this host; Google is not contacted again
until it expires."""
from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel


class Session(BaseModel):
    sub: str  # stable Google user id — the per-user data partition key
    email: str
    # Session-generation stamp at issue time (see auth/registry.py). A request is
    # rejected when this is older than the user's current generation, so a
    # password change / reset / delete can revoke every live token at once.
    # Defaults to 0 so cookies minted before revocation existed still decode.
    gen: int = 0


class SessionCodec:
    def __init__(self, key: str | bytes, ttl: int) -> None:
        self._fernet = Fernet(key)
        self._ttl = ttl

    def issue(self, session: Session) -> str:
        return self._fernet.encrypt(session.model_dump_json().encode()).decode()

    def read(self, token: str) -> Session | None:
        try:
            raw = self._fernet.decrypt(token.encode(), ttl=self._ttl)
        except (InvalidToken, ValueError, TypeError):
            return None
        return Session.model_validate_json(raw)
