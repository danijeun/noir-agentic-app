"""Verify a Google-issued OpenID Connect ID token.

The SPA does the OAuth Authorization Code + PKCE flow and exchanges the code
for an ID token entirely in the browser. We only verify the resulting JWT:
fetch Google's PUBLIC signing keys (cached by PyJWKClient), check the RS256
signature, issuer, audience and expiry. The single outbound host this touches
is egress.GOOGLE_JWKS_HOST — public keys in, nothing out."""
from __future__ import annotations

import json
import urllib.parse
import urllib.request

import jwt
from jwt import PyJWKClient

from noir_agentic_demo.egress import GOOGLE_JWKS_HOST, GOOGLE_TOKEN_HOST

# Built from the allowlisted hosts so the literal endpoints live in exactly one
# place and match the egress guard.
_CERTS_URL = f"https://{GOOGLE_JWKS_HOST}/oauth2/v3/certs"
_TOKEN_URL = f"https://{GOOGLE_TOKEN_HOST}/token"
_ISSUERS = ("https://accounts.google.com", "accounts.google.com")


def exchange_code(
    *, client_id: str, client_secret: str, code: str, code_verifier: str, redirect_uri: str
) -> str:
    """Exchange an authorization code for an ID token at Google's token
    endpoint (confidential Web client + PKCE). Returns the raw ID token JWT.
    urllib is used (not httpx) so the call is plainly host-confined and adds no
    dependency; it still passes through the socket egress guard."""
    body = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "code_verifier": code_verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
    ).encode()
    req = urllib.request.Request(
        _TOKEN_URL,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310 — fixed https host
            payload = json.loads(resp.read().decode())
    except Exception as exc:  # noqa: BLE001 — any failure is an auth failure
        raise IdentityError(f"token exchange failed: {exc}") from exc
    id_token = payload.get("id_token")
    if not id_token:
        raise IdentityError("token endpoint returned no id_token")
    return id_token


class IdentityError(RuntimeError):
    """Raised when an ID token fails verification."""


class GoogleIdentity:
    sub: str
    email: str

    def __init__(self, sub: str, email: str) -> None:
        self.sub = sub
        self.email = email


class GoogleVerifier:
    def __init__(self, client_id: str) -> None:
        self._client_id = client_id
        # PyJWKClient caches keys in-process and refreshes on rotation.
        self._jwks = PyJWKClient(_CERTS_URL)

    def verify(self, id_token: str) -> GoogleIdentity:
        try:
            signing_key = self._jwks.get_signing_key_from_jwt(id_token)
            claims = jwt.decode(
                id_token,
                signing_key.key,
                algorithms=["RS256"],
                audience=self._client_id,
                issuer=list(_ISSUERS),
                options={"require": ["sub", "exp", "iss", "aud"]},
            )
        except Exception as exc:  # noqa: BLE001 — any failure is an auth failure
            raise IdentityError(str(exc)) from exc

        sub = claims.get("sub")
        email = claims.get("email", "")
        if not sub:
            raise IdentityError("token missing subject")
        # v1: any Google account may sign in. (Domain/email allowlisting would be
        # added here for the multi-tenant product.)
        return GoogleIdentity(sub=sub, email=email)
