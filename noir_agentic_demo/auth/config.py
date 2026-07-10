"""Auth configuration — all values from env (never hardcode secrets)."""
from __future__ import annotations

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class AuthSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="NOIR_AUTH_", env_file=".env", extra="ignore"
    )

    # When False the bridge runs as a single local user (no Google needed) so
    # the offline/stub demo and the test suite keep working unchanged.
    enabled: bool = False
    # OAuth 2.0 Web client ID from Google Cloud (public; safe to ship to browser).
    google_client_id: str = ""
    # Client secret for the same Web client. Google Web clients are confidential
    # clients: the authorization-code exchange requires this secret (PKCE alone
    # is not accepted). Stays server-side, never shipped to the browser.
    google_client_secret: SecretStr = SecretStr("")
    # Fernet key for signing/encrypting our own session cookie. Auto-generated
    # and persisted to .env on first use if absent (see runner._env_key).
    session_key: SecretStr = SecretStr("")
    # Session lifetime in seconds (default 7 days).
    session_ttl: int = 7 * 24 * 3600
    # Cookie name + Secure flag. Secure must be True behind real TLS; left False
    # for http://localhost development.
    cookie_name: str = "noir_session"
    cookie_secure: bool = False

    @property
    def local_only(self) -> bool:
        return not self.enabled
