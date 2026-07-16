"""Ties auth config + session codec + Google verifier together and provides the
FastAPI `current_user` dependency. One instance per process, built by the bridge."""
from __future__ import annotations

from fastapi import HTTPException, Request, Response

from noir_agentic_demo.auth.config import AuthSettings
from noir_agentic_demo.auth.google import GoogleVerifier, IdentityError, exchange_code
from noir_agentic_demo.auth.local import CredentialError, LocalUserStore
from noir_agentic_demo.auth.registry import SessionRegistry
from noir_agentic_demo.auth.session import Session, SessionCodec

# Fixed identity used when auth is disabled (single local-user demo / tests).
LOCAL_SESSION = Session(sub="local", email="local@localhost")


class AuthContext:
    def __init__(
        self,
        settings: AuthSettings,
        session_key: str | bytes,
        user_store: LocalUserStore | None = None,
        registry: SessionRegistry | None = None,
    ) -> None:
        self.settings = settings
        self._codec = SessionCodec(session_key, settings.session_ttl)
        self._verifier = (
            GoogleVerifier(settings.google_client_id)
            if settings.enabled and settings.google_client_id
            else None
        )
        # Host-local email/password identities (egress option A). Present only
        # when auth is enabled; None disables every password route.
        self._users = user_store
        # Session-generation registry: the revocation backbone. Defaults to an
        # in-memory (non-persistent) registry so tests / local mode work unchanged;
        # the bridge passes a disk-backed one for real deployments.
        self._sessions = registry or SessionRegistry(session_key)

    @property
    def password_enabled(self) -> bool:
        return self._users is not None

    # ---- email/password (host-local, no email sent) -----------------------
    def sign_up(self, email: str, password: str, response: Response) -> tuple[Session, str]:
        """Create a host-local account and sign the user in immediately
        (option A). Returns the session and the verify token to display."""
        users = self._require_users()
        try:
            user, verify_token = users.create(email, password)
        except CredentialError as exc:
            raise HTTPException(400, str(exc)) from exc
        return self._issue(user.sub, user.email, response), verify_token

    def sign_in_with_password(self, email: str, password: str, response: Response) -> Session:
        users = self._require_users()
        try:
            user = users.authenticate(email, password)
        except CredentialError as exc:
            raise HTTPException(401, str(exc)) from exc
        return self._issue(user.sub, user.email, response)

    def verify_email(self, token: str) -> bool:
        return self._require_users().verify_email(token) is not None

    def start_password_reset(self, email: str) -> str | None:
        return self._require_users().start_reset(email)

    def reset_password(self, token: str, new_password: str) -> None:
        try:
            user = self._require_users().reset(token, new_password)
        except CredentialError as exc:
            raise HTTPException(400, str(exc)) from exc
        # Revoke every live session for this user: a reset means the old holder
        # (possibly an attacker) must be logged out everywhere.
        self._sessions.bump(user.sub)

    def change_password(self, sub: str, old_password: str, new_password: str) -> None:
        try:
            self._require_users().change_password(sub, old_password, new_password)
        except CredentialError as exc:
            raise HTTPException(400, str(exc)) from exc
        # A password change invalidates all other sessions (standard "you've been
        # signed out on other devices" behaviour) — including any stolen cookie.
        self._sessions.bump(sub)

    def delete_account(self, sub: str, response: Response) -> bool:
        deleted = self._require_users().delete(sub)
        # Kill live tokens first, then drop the registry row for the gone user.
        self._sessions.bump(sub)
        self._sessions.forget(sub)
        self.sign_out(response)
        return deleted

    def is_verified(self, sub: str) -> bool:
        user = self._users.get_by_sub(sub) if self._users else None
        # Google identities (and local-disabled mode) have no record here; treat
        # them as verified — verification is a password-account concept only.
        return True if user is None else user.verified

    def _require_users(self) -> LocalUserStore:
        if self._users is None:
            raise HTTPException(503, "password auth not configured")
        return self._users

    # ---- login: exchange the auth code, verify the ID token, set cookie ----
    def sign_in_with_code(
        self, code: str, code_verifier: str, redirect_uri: str, response: Response
    ) -> Session:
        if self._verifier is None:
            raise HTTPException(503, "auth not configured")
        try:
            id_token = exchange_code(
                client_id=self.settings.google_client_id,
                client_secret=self.settings.google_client_secret.get_secret_value(),
                code=code,
                code_verifier=code_verifier,
                redirect_uri=redirect_uri,
            )
            ident = self._verifier.verify(id_token)
        except IdentityError as exc:
            raise HTTPException(401, f"sign-in failed: {exc}") from exc
        return self._issue(ident.sub, ident.email, response)

    def _issue(self, sub: str, email: str, response: Response) -> Session:
        """Mint a session stamped with the user's CURRENT generation and set it
        as the cookie. Any later bump of that generation invalidates this token."""
        session = Session(sub=sub, email=email, gen=self._sessions.generation(sub))
        self._set_cookie(response, self._codec.issue(session))
        return session

    def sign_out(self, response: Response, sub: str | None = None) -> None:
        response.delete_cookie(self.settings.cookie_name, path="/")
        # Best-effort server-side revocation: deleting the cookie only stops THIS
        # browser from sending it. Bumping the generation makes the token itself
        # dead everywhere, so a copied cookie cannot be replayed after logout.
        if sub:
            self._sessions.bump(sub)

    def _set_cookie(self, response: Response, token: str) -> None:
        response.set_cookie(
            self.settings.cookie_name,
            token,
            max_age=self.settings.session_ttl,
            httponly=True,
            secure=self.settings.cookie_secure,
            samesite="lax",
            path="/",
        )

    # ---- the dependency: resolve the current user or 401 ----
    def current_user(self, request: Request) -> Session:
        if self.settings.local_only:
            return LOCAL_SESSION
        token = request.cookies.get(self.settings.cookie_name)
        session = self._codec.read(token) if token else None
        if session is None:
            raise HTTPException(401, "not authenticated")
        # Reject a token whose generation has been revoked (password change/reset/
        # delete/logout since it was issued) even though it is otherwise valid and
        # unexpired. This is what makes a stolen cookie killable.
        if session.gen != self._sessions.generation(session.sub):
            raise HTTPException(401, "session expired, please sign in again")
        return session
