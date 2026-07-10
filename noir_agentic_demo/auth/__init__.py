"""Google OAuth (Authorization Code + PKCE) + per-user session layer.

The browser performs the OAuth dance and obtains a Google ID token; this module
only *verifies* that token against Google's PUBLIC signing keys (JWKS) and then
issues our own encrypted, host-local session cookie. No prompt or conversation
content ever reaches Google — the only auth egress is the JWKS fetch (see
egress.GOOGLE_JWKS_HOST and CLAUDE.md §2)."""
