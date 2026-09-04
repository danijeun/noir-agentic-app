"""FastAPI bridge: exposes the Runner to the assistant-ui React frontend.

Localhost-only by design. This server is a thin transport over the trusted
agentic layer — it adds NO new egress beyond the auth-only Google JWKS fetch
used to verify sign-ins (CLAUDE.md §2). Every model call still goes through the
Neural Crypto router via the Runner, and the socket-level egress guard
(installed when the Runner is built) remains the keystone. Uploaded files are
parsed locally into a per-user in-process DocumentStore and never leave the host
except, as ordinary prompt context, through the router.

Auth: Google OAuth (Authorization Code + PKCE) is performed in the browser; the
resulting ID token is POSTed here, verified against Google's public keys, and
exchanged for our own host-local session cookie. Every /api data route requires
that session and is partitioned by the user's Google `sub`, so conversations
and uploaded documents are private per user. When NOIR_AUTH_ENABLED is false the
bridge runs as a single local user (offline/stub demo).

The browser talks only to this origin (plus Google's own auth endpoints during
sign-in); static SPA assets are self-hosted from web/dist. No third-party CDNs,
no analytics, no Assistant Cloud."""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import openai
from fastapi import Depends, FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from noir_agentic_demo.api.guards import (
    RateLimiter,
    allowed_origin_hosts,
    check_origin,
    is_public_deployment,
)
from noir_agentic_demo.auth.context import AuthContext
from noir_agentic_demo.auth.local import LocalUserStore
from noir_agentic_demo.auth.registry import SessionRegistry
from noir_agentic_demo.auth.session import Session
from noir_agentic_demo.conversations.store import TurnRecord
from noir_agentic_demo.demo.explainer import ZONES, trust_banner
from noir_agentic_demo.loop.types import ConsentDecision, ConsentRequest, StepRecord
from noir_agentic_demo.model_client.types import Message
from noir_agentic_demo.runner import Runner, UserSpace, _env_key

SPA_DIST = Path(__file__).resolve().parent.parent.parent / "web" / "dist"

# Hard caps on untrusted client input. Uploads are read fully into memory and
# parsed locally, so an unbounded file is a trivial OOM; the task string rides
# into the model context. Generous for the demo, finite by design.
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB per file
MAX_UPLOAD_FILES = 10
MAX_TASK_CHARS = 16_000
MAX_IMPORT_TURNS = 2_000  # cap on a single imported conversation
MAX_IMPORT_TURN_CHARS = 200_000  # per-turn content cap on an imported conversation

# Whole-request body ceilings enforced by BodySizeLimitMiddleware (below), so a
# single oversized request can never be read fully into memory before its
# per-field caps run. JSON/urlencoded routes get a tight cap; multipart upload
# routes get a larger one sized to the per-file/-count upload limits (the actual
# per-file bytes are still bounded by _read_capped).
MAX_JSON_BODY_BYTES = 16 * 1024 * 1024  # 16 MB — generous for imports, finite
MAX_MULTIPART_BODY_BYTES = MAX_UPLOAD_FILES * MAX_UPLOAD_BYTES + 8 * 1024 * 1024

# Credential-attempt rate limit (per client IP): generous enough for honest use,
# tight enough to blunt brute-forcing. Applied to the sensitive auth POSTs.
_auth_limiter = RateLimiter(max_attempts=20, window_s=60.0)

# Per-user chat rate limit (keyed by the signed-in user's sub, not IP): keeps one
# user from monopolizing the shared router quota and blunts runaway/bot clients.
# Generous for honest interactive use; each turn can be a multi-call search.
# Overridable via env for load testing / different deployments.
_chat_limiter = RateLimiter(
    max_attempts=int(os.environ.get("NOIR_CHAT_RATE_MAX", "30")),
    window_s=float(os.environ.get("NOIR_CHAT_RATE_WINDOW_S", "60")),
)

# Search-consent disclosure shown in the UI before any query reaches Brave.
BRAVE_DISCLOSURE = (
    "By continuing, you consent to send this search query to the Brave Search "
    "API. A record of search queries submitted to the Brave Search API via a "
    "customer's Search API account is retained for a maximum of 90 days for "
    "billing and troubleshooting, subject to Brave's legal obligations "
    "(see Brave's Privacy Policy). The query is sent exactly as shown."
)

# How long the episode thread parks waiting for the user to answer a consent
# prompt. On timeout the search is treated as declined and the agent falls back
# to its own knowledge — no query leaves the host.
#
# Kept SHORT deliberately (was 180s): if the browser never renders the dialog —
# a buffered stream, an old WebKit, a rejected consent POST — this wait is pure
# dead air with no UI and no error, and it repeats once per search the agent
# wants. 60s reads as "declined"; three minutes reads as "the app is broken"
# (docs/safari-consent-plan.md §1).
CONSENT_TIMEOUT_S = float(os.environ.get("NOIR_CONSENT_TIMEOUT_S", "60"))

# How long to wait for the BROWSER to acknowledge that it is showing the prompt,
# before the full decision timeout above even starts. The ack proves a human is
# actually looking at a dialog; without it there is no one to wait for, so the
# agent gives up in seconds instead of burning the whole consent window on a
# prompt that was never delivered (docs/safari-consent-plan.md §4 Tier 2).
CONSENT_ACK_TIMEOUT_S = float(os.environ.get("NOIR_CONSENT_ACK_TIMEOUT_S", "12"))

# This process's identity. `_pending_consent` is in-process state, so a consent
# POST that lands on a DIFFERENT instance than the one holding the parked
# episode can never work — behind a load balancer with more than one backend
# that happens routinely and, before this, presented as an unexplained 404 (or,
# in the deployed build, as nothing at all). Stamping the instance lets the
# mismatch name itself instead of hiding as "no such pending consent".
INSTANCE_ID = uuid.uuid4().hex[:8]

# Idle gap after which the chat stream emits a contentless heartbeat line. Two
# jobs: (1) force a flush through any intermediary that is buffering our small
# NDJSON chunks (the prime suspect for the dialog never appearing in Safari),
# (2) keep the connection from idling out at a fronting proxy during a long
# router call. Counts/timings only — never content (CLAUDE.md §2.4).
STREAM_HEARTBEAT_S = float(os.environ.get("NOIR_STREAM_HEARTBEAT_S", "5"))

# Filler on the FIRST stream line. Some intermediaries (and WebKit itself) hold
# a streamed response until a buffer threshold is reached; our first real event
# is ~60 bytes, so nothing reaches JS until much later — by which time the
# episode is already parked waiting for a consent answer that cannot come. The
# pad rides INSIDE the `start` event (an ignored field) so every line stays
# valid NDJSON and the event order is unchanged.
STREAM_PAD = " " * 2048

# Pending consent prompts, keyed by a one-shot id. Each slot carries a
# threading.Event the parked episode waits on, the owning user's `sub` (so only
# that user can answer), and the eventual decision. Process-local; never
# persisted, never transmitted.
_pending_consent: dict[str, dict] = {}
_pending_lock = threading.Lock()

# Conversations whose user ticked "auto-consent": further searches in that
# conversation skip the dialog and proceed with the user's own prompt. In-memory
# only (resets on restart), per conversation id.
_auto_consent: set[str] = set()


def await_consent(
    creq: ConsentRequest, *, sub: str, emit: "Callable[[dict], None]"
) -> ConsentDecision:
    """Park the calling (episode) thread until the user answers a search-consent
    prompt, and hand back their decision.

    Two delivery paths, one prompt: the prompt is pushed to `emit` (the chat
    stream) AND left readable at GET /api/chat/pending, so the dialog still
    appears when the stream event is lost or buffered. Two timeouts, too — a
    short one for the browser to ACKNOWLEDGE that a human is looking at it, then
    the real window for that human to decide. An unacknowledged prompt is
    abandoned in seconds instead of parking the episode on dead air nobody can
    end (docs/safari-consent-plan.md §0-REV).

    Every negative outcome carries a distinct `reason` so a trace read after the
    fact distinguishes "the user said no" (the gate working) from "we never
    reached the user" (the UI failing)."""
    pending_id = uuid.uuid4().hex
    ev = threading.Event()
    ack = threading.Event()
    payload = {
        "type": "consent_required",
        "pending_id": pending_id,
        "query": creq.query,
        "reason": creq.reason,
        "user_input": creq.user_input,
        "disclosure": BRAVE_DISCLOSURE,
        "instance": INSTANCE_ID,
    }
    with _pending_lock:
        _pending_consent[pending_id] = {
            "event": ev, "ack": ack, "decision": None,
            "sub": sub, "payload": payload, "created": time.time(),
        }
    emit(payload)

    def abandon(status: str, reason: str) -> ConsentDecision:
        """Give up on this prompt: drop the slot, tell the browser to take the
        dialog down, and say on the stream why the answer that follows has no
        search behind it."""
        with _pending_lock:
            _pending_consent.pop(pending_id, None)
        emit({"type": "consent_expired", "pending_id": pending_id})
        emit({"type": "status", "step": 0, "text": status})
        return ConsentDecision(approved=False, query=creq.query, reason=reason)

    if not ack.wait(timeout=CONSENT_ACK_TIMEOUT_S):
        return abandon(
            "search skipped — the consent prompt never reached your browser",
            "consent prompt was never acknowledged by the browser",
        )
    granted = ev.wait(timeout=CONSENT_TIMEOUT_S)
    with _pending_lock:
        slot = _pending_consent.pop(pending_id, None)
    if not granted or slot is None or slot["decision"] is None:
        return abandon(
            "search declined — no consent received",
            "consent prompt expired without an answer",
        )
    return slot["decision"]


def sensitive_auth(request: Request) -> None:
    """Dependency for auth POSTs: CSRF origin check + credential rate limit."""
    check_origin(request)
    _auth_limiter.dependency(request)

class BodySizeLimitMiddleware:
    """Reject over-large request bodies before the app reads them into memory.

    Pure ASGI so it can shed a request without buffering it (unlike a
    BaseHTTPMiddleware). Two defenses: an upfront Content-Length check (covers
    every honest client and most attacks), and a streaming byte counter for
    chunked/unknown-length bodies. Multipart upload routes get a larger ceiling
    than JSON routes. Returns 413 without ever invoking the downstream app."""

    def __init__(self, app, json_limit: int, multipart_limit: int) -> None:
        self.app = app
        self._json = json_limit
        self._multipart = multipart_limit

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        content_type = headers.get(b"content-type", b"").decode("latin-1").lower()
        limit = self._multipart if content_type.startswith("multipart/") else self._json

        cl = headers.get(b"content-length")
        if cl is not None:
            try:
                if int(cl) > limit:
                    await self._reject(send)
                    return
            except ValueError:
                pass

        # Missing/untrusted Content-Length: count bytes as they arrive and abort the
        # moment the limit is passed, before the app has produced a response.
        total = 0
        exceeded = False

        async def guarded_receive():
            nonlocal total, exceeded
            message = await receive()
            if message["type"] == "http.request":
                total += len(message.get("body", b""))
                if total > limit:
                    exceeded = True
            return message

        started = False

        async def guarded_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, guarded_receive, guarded_send)
        except Exception:
            if exceeded and not started:
                await self._reject(send)
                return
            raise
        if exceeded and not started:
            await self._reject(send)

    @staticmethod
    async def _reject(send) -> None:
        await send({
            "type": "http.response.start",
            "status": 413,
            "headers": [(b"content-type", b"application/json")],
        })
        await send({
            "type": "http.response.body",
            "body": b'{"detail":"request body too large"}',
        })


app = FastAPI(title="NOIR Agentic Layer")
app.add_middleware(
    BodySizeLimitMiddleware,
    json_limit=MAX_JSON_BODY_BYTES,
    multipart_limit=MAX_MULTIPART_BODY_BYTES,
)

# Same-origin in production (SPA served below). CORS is opened to localhost so a
# Vite dev server (5173) can talk to this API during development, and to the
# deployment's own public origin(s) (NOIR_PUBLIC_ORIGIN) when fronted by a proxy
# — same-origin SPA requests don't trigger CORS, but this keeps any non-default
# fronting working. allow_credentials is required so the session cookie rides.
_cors_origins = sorted(
    {f"http://{h}" for h in allowed_origin_hosts()}
    | {f"https://{h}" for h in allowed_origin_hosts()}
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

log = logging.getLogger("noir.api")
# Ensure our INFO lines (router liveness, masked key fingerprint, health probes)
# actually reach the console. Under uvicorn the root logger has no handler for
# "noir.api", so attach one at INFO without disturbing uvicorn's own handlers.
if not log.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(levelname)s:     [noir.api] %(message)s"))
    log.addHandler(_h)
    log.setLevel(logging.INFO)
    log.propagate = False

# The Runner installs the egress guard on construction.
runner = Runner()

# Startup liveness probe: fail LOUD and legible if the Neural Crypto router is
# unreachable (e.g. a 502 upstream outage), instead of letting it surface only
# mid-chat as a raw gateway error. Non-fatal — the server still boots so the SPA
# and a clear /api/health can be served. Counts/codes only, never content.
# Masked key fingerprint (first 6 + last 4, never the full secret) so the log can
# confirm *which* NOIR API key is loaded without leaking it (CLAUDE.md §2.5).
_key = runner.cfg.api_key.get_secret_value()
if _key:
    _key_fp = f"{_key[:6]}…{_key[-4:]} (len={len(_key)})"
else:
    _key_fp = "<empty>"
_router_ok, _router_detail = runner.client.health_detail()
if _router_ok:
    log.info(
        "Neural Crypto router: %s (backend=%s, model=%s, key=%s)",
        _router_detail, runner.cfg.backend, runner.cfg.model, _key_fp,
    )
else:
    log.warning(
        "Neural Crypto router NOT READY: %s (backend=%s, key=%s)",
        _router_detail, runner.cfg.backend, _key_fp,
    )
# Host-local email/password store (egress option A — no email is ever sent).
# Built only when auth is enabled; shares the no-auto-mint key discipline so a
# restart never orphans the encrypted credentials.
AUTH_USERS_PATH = os.environ.get("NOIR_AUTH_USERS_PATH", "auth_store/users.json.enc")
user_store = (
    LocalUserStore(
        AUTH_USERS_PATH, _env_key("NOIR_AUTH_USERS_KEY", required=runner.auth.enabled)
    )
    if runner.auth.enabled
    else None
)
# Same footgun guard as the conversation key: when auth is enabled (a real
# deployment), the session-signing key must be provisioned, not auto-minted —
# otherwise a restart silently invalidates every live session.
_session_key = _env_key("NOIR_AUTH_SESSION_KEY", required=runner.auth.enabled)
# Disk-backed session-generation registry (revocation backbone) only when auth is
# a real deployment; otherwise the in-memory default keeps tests/local unchanged.
_session_registry = (
    SessionRegistry(
        _session_key,
        os.environ.get("NOIR_AUTH_SESSIONS_PATH", "auth_store/sessions.json.enc"),
    )
    if runner.auth.enabled
    else None
)
auth = AuthContext(
    runner.auth,
    _session_key,
    user_store=user_store,
    registry=_session_registry,
)


def current_user(request: Request) -> Session:
    return auth.current_user(request)


def user_space(user: Session = Depends(current_user)) -> UserSpace:
    return runner.space(user.sub)


# ----------------------------------------------------------------- models
class ChatRequest(BaseModel):
    task: str
    conversation_id: str | None = None
    # UI mode selector: "auto" (default, self-deciding), "chat" (no egress), or
    # "search" (force a web search). Unknown values fall back to auto-classify.
    mode: str | None = None
    # Project this (new) conversation belongs to, or None for an unfiled chat.
    # Only used when a conversation is created; ignored for an existing one
    # (its stored project_id wins).
    project_id: str | None = None
    # Standing search-consent for this turn: when true the user has flipped the
    # composer's auto-search toggle, so web searches are approved without the
    # per-query consent dialog. Off by default (each search prompts).
    auto_consent: bool = False
    # IDs of files uploaded to this conversation that the user attached to THIS
    # turn (via the composer "+"). Resolved to display metadata and stored on the
    # user turn so the chat renders file chips inline. Unknown IDs are ignored.
    file_ids: list[str] = []


class CallbackRequest(BaseModel):
    code: str
    code_verifier: str
    redirect_uri: str


class CredentialsRequest(BaseModel):
    email: str
    password: str


class TokenRequest(BaseModel):
    token: str


class EmailRequest(BaseModel):
    email: str


class ResetRequest(BaseModel):
    token: str
    password: str


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


def _trace_dict(trace) -> dict:
    return {
        "step": trace.step,
        "thinking": trace.thinking,
        "tool_query": trace.tool_query,
        "tool_reason": trace.tool_reason,
        "observation": trace.observation,
        "sources": [s.model_dump() for s in trace.sources],
    }


def _turn_dict(rec: TurnRecord) -> dict:
    return {
        "role": rec.role,
        "content": rec.content,
        "traces": [_trace_dict(t) for t in rec.traces],
        "doc_chunks": [c.model_dump() for c in rec.doc_chunks],
        "files": [f.model_dump() for f in rec.files],
        "meta": rec.meta,
    }


def _meta_line(rep) -> str:
    total_tokens = sum(s.usage.total_tokens for s in rep.result.steps)
    line = (
        f"mode {rep.mode} · {len(rep.result.steps)} step(s) · "
        f"{total_tokens} tokens · {rep.duration_s:.1f} s"
    )
    if rep.return_ is not None:
        line += f" · return {rep.return_:.2f}"
    return line


# --------------------------------------------------------------- auth routes
@app.get("/api/auth/me")
def auth_me(user: Session = Depends(current_user)) -> dict:
    return {"sub": user.sub, "email": user.email, "verified": auth.is_verified(user.sub)}


@app.post("/api/auth/callback", dependencies=[Depends(sensitive_auth)])
def auth_callback(req: CallbackRequest, response: Response) -> dict:
    session = auth.sign_in_with_code(
        req.code, req.code_verifier, req.redirect_uri, response
    )
    return {"sub": session.sub, "email": session.email}


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response) -> dict:
    # Resolve the caller best-effort (never 401 a logout) so we can revoke the
    # session server-side, not just delete the browser cookie.
    try:
        sub = auth.current_user(request).sub
    except HTTPException:
        sub = None
    auth.sign_out(response, sub=sub)
    return {"ok": True}


# ---- email/password (host-local, no email sent — egress option A) --------
@app.post("/api/auth/signup", dependencies=[Depends(sensitive_auth)])
def auth_signup(req: CredentialsRequest, response: Response) -> dict:
    session, verify_token = auth.sign_up(req.email, req.password, response)
    # The verify token is returned for the UI to display; it is never emailed.
    return {"sub": session.sub, "email": session.email, "verify_token": verify_token}


@app.post("/api/auth/login", dependencies=[Depends(sensitive_auth)])
def auth_login(req: CredentialsRequest, response: Response) -> dict:
    session = auth.sign_in_with_password(req.email, req.password, response)
    return {"sub": session.sub, "email": session.email}


@app.post("/api/auth/verify", dependencies=[Depends(sensitive_auth)])
def auth_verify(req: TokenRequest) -> dict:
    return {"ok": auth.verify_email(req.token)}


@app.post("/api/auth/forgot", dependencies=[Depends(sensitive_auth)])
def auth_forgot(req: EmailRequest) -> dict:
    # Always 200 (no account-existence oracle).
    #
    # On a LOCAL demo the reset token is returned for the UI to show (there is
    # no email channel). On a PUBLIC deployment that would be an account-takeover
    # oracle: any unauthenticated caller who knows a registered email would get a
    # working reset token. So the token is generated-and-dropped there — the row
    # is still marked for reset but the secret never leaves the host. Self-service
    # reset is effectively disabled on public deployments; an authenticated user
    # can still rotate via /api/auth/change-password.
    token = auth.start_password_reset(req.email)
    if is_public_deployment():
        return {"ok": True}
    return {"ok": True, "reset_token": token}


@app.post("/api/auth/reset", dependencies=[Depends(sensitive_auth)])
def auth_reset(req: ResetRequest) -> dict:
    auth.reset_password(req.token, req.password)
    return {"ok": True}


@app.post("/api/auth/change-password", dependencies=[Depends(check_origin)])
def auth_change_password(
    req: ChangePasswordRequest, user: Session = Depends(current_user)
) -> dict:
    auth.change_password(user.sub, req.old_password, req.new_password)
    return {"ok": True}


@app.delete("/api/auth/account", dependencies=[Depends(check_origin)])
def auth_delete_account(response: Response, user: Session = Depends(current_user)) -> dict:
    # Purge host-local state first, then drop the credential + session.
    runner.purge_user(user.sub)
    auth.delete_account(user.sub, response)
    return {"ok": True}


# ------------------------------------------------------------- meta routes
@app.get("/api/config")
def config() -> dict:
    cfg = runner.cfg
    return {
        "deployment": cfg.deployment,
        "backend": cfg.backend,
        "host": cfg.router_host,
        "model": cfg.model,
        "banner": trust_banner(cfg.deployment, cfg.backend),
        "zones": ZONES,
        "auth_enabled": runner.auth.enabled,
        "google_client_id": runner.auth.google_client_id,
        "password_auth": auth.password_enabled,
    }


@app.get("/api/health")
def health() -> dict:
    """Live router-reachability probe for the SPA to surface a status banner.
    Re-checked on demand (not cached) so a recovered upstream clears the warning
    without a server restart. Returns a legible reason; no content, codes only."""
    ok, detail = runner.client.health_detail()
    log.info("Router health probe: ok=%s (%s) key=%s", ok, detail, _key_fp)
    return {
        "ok": ok,
        "detail": detail,
        "backend": runner.cfg.backend,
        "model": runner.cfg.model,
        "key_fingerprint": _key_fp,
    }


# ---------------------------------------------------------- conversations
@app.get("/api/conversations")
def list_conversations(
    project_id: str | None = None,
    unfiled: bool = False,
    space: UserSpace = Depends(user_space),
) -> list[dict]:
    return [
        m.model_dump()
        for m in space.conversations.list(project_id=project_id, unfiled=unfiled)
    ]


# Cap on returned hits and the shortest query we'll scan for (decrypting every
# conversation is not free; a 1-char query matches almost everything).
SEARCH_LIMIT = 50
SEARCH_MIN_LEN = 2


@app.get("/api/conversations/search")
def search_conversations(
    q: str,
    project_id: str | None = None,
    unfiled: bool = False,
    space: UserSpace = Depends(user_space),
) -> list[dict]:
    """Full-text search over the signed-in user's conversation titles and
    message content. Host-local decrypt-and-scan — no egress."""
    if len(q.strip()) < SEARCH_MIN_LEN:
        return []
    hits = space.conversations.search(q, project_id=project_id, unfiled=unfiled)
    return [
        {
            "id": h.meta.id,
            "title": h.meta.title,
            "updated": h.meta.updated,
            "snippet": h.snippet,
            "matched_in": h.matched_in,
        }
        for h in hits[:SEARCH_LIMIT]
    ]


class ConvPatch(BaseModel):
    title: str | None = None
    # Use the sentinel "" to unfile (move out of any project); a non-empty
    # string moves into that project; None leaves the project unchanged.
    project_id: str | None = None
    move_project: bool = False  # set True to apply project_id (incl. unfile)


@app.patch("/api/conversations/{conv_id}", dependencies=[Depends(check_origin)])
def patch_conversation(
    conv_id: str, req: ConvPatch, space: UserSpace = Depends(user_space)
) -> dict:
    try:
        if req.title is not None:
            space.conversations.rename(conv_id, req.title)
        if req.move_project:
            space.conversations.set_project(conv_id, req.project_id or None)
        return space.conversations.meta(conv_id).model_dump()
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


class CreateConvRequest(BaseModel):
    title: str = "New chat"
    project_id: str | None = None


@app.post("/api/conversations", dependencies=[Depends(check_origin)])
def create_conversation(
    req: CreateConvRequest, space: UserSpace = Depends(user_space)
) -> dict:
    """Create an empty conversation up front. Used when the user attaches a file
    before sending the first message: the file needs a conversation to live in
    and be indexed against before the episode runs."""
    return space.conversations.create(req.title, req.project_id).model_dump()


@app.get("/api/conversations/{conv_id}")
def load_conversation(conv_id: str, space: UserSpace = Depends(user_space)) -> list[dict]:
    return [_turn_dict(r) for r in space.conversations.load(conv_id)]


@app.delete("/api/conversations/{conv_id}")
def delete_conversation(conv_id: str, space: UserSpace = Depends(user_space)) -> dict:
    space.conversations.delete(conv_id)
    return {"ok": True}


class TruncateRequest(BaseModel):
    keep: int


@app.post("/api/conversations/{conv_id}/truncate")
def truncate_conversation(
    conv_id: str, req: TruncateRequest, space: UserSpace = Depends(user_space)
) -> dict:
    """Rewind a conversation to its first `keep` turns. Backs edit-resend and
    regenerate: the client rewinds the store, then POSTs the new (or repeated)
    user turn through /api/chat as usual."""
    if req.keep < 0:
        raise HTTPException(400, "keep must be >= 0")
    try:
        space.conversations.truncate(conv_id, req.keep)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"ok": True}


class ImportRequest(BaseModel):
    title: str = "Imported conversation"
    turns: list[TurnRecord] = []


@app.get("/api/conversations/{conv_id}/export")
def export_conversation(conv_id: str, space: UserSpace = Depends(user_space)) -> dict:
    """Decrypt a conversation into plain JSON for a host-local download/backup.
    Stays on the box (the browser saves it); nothing is transmitted off-host."""
    try:
        meta = space.conversations.meta(conv_id)
        turns = space.conversations.load(conv_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"version": 1, "title": meta.title, "turns": [_turn_dict(t) for t in turns]}


@app.post("/api/conversations/import")
def import_conversation(req: ImportRequest, space: UserSpace = Depends(user_space)) -> dict:
    """Re-encrypt a previously exported conversation into THIS user's space as a
    new conversation. Bounded to keep an untrusted upload finite."""
    if len(req.turns) > MAX_IMPORT_TURNS:
        raise HTTPException(413, f"too many turns (max {MAX_IMPORT_TURNS})")
    if any(len(t.content) > MAX_IMPORT_TURN_CHARS for t in req.turns):
        raise HTTPException(413, f"a turn exceeds {MAX_IMPORT_TURN_CHARS} characters")
    meta = space.conversations.create(req.title or "Imported conversation")
    for turn in req.turns:
        # ts is re-stamped on append; preserve role/content/traces/doc_chunks/meta.
        turn.ts = 0.0
        space.conversations.append(meta.id, turn)
    return {"id": meta.id, "title": meta.title, "turns": len(req.turns)}


# ----------------------------------------------------------------- files
# Files are persisted, encrypted, host-local, and scoped two ways: to a PROJECT
# (shared across the project's chats) or to a single CONVERSATION. Both are
# served by the same EncryptedFileStore; the routes below just pick the store.
# Upload/preview add NO new egress — bytes stay on the host (CLAUDE.md §2).
async def _read_capped(f: UploadFile, limit: int) -> bytes:
    """Read an upload in chunks, aborting as soon as it exceeds `limit`. A plain
    `await f.read()` buffers the WHOLE body first, so a single oversized file is a
    trivial OOM before any size check runs — this bounds peak memory to `limit`
    (+ one chunk) per file instead."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await f.read(1024 * 1024)  # 1 MB at a time
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(
                413, f"{f.filename or 'file'} exceeds {limit // (1024 * 1024)} MB"
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def _ingest(files: list[UploadFile], store) -> dict:
    if len(files) > MAX_UPLOAD_FILES:
        raise HTTPException(413, f"too many files (max {MAX_UPLOAD_FILES})")
    added = []
    for f in files:
        data = await _read_capped(f, MAX_UPLOAD_BYTES)
        added.append(store.add(f.filename or "upload", data, f.content_type or ""))
    # `added` lets the composer capture exactly the files from THIS upload (to
    # attach them to the outgoing turn) without racing on the full list.
    return _files_payload(store, added)


def _files_payload(store, added=None) -> dict:
    files = [m.model_dump() for m in store.documents]  # _load runs first, so
    return {                                           # `unreadable` is fresh
        "files": files,
        "chunks": len(store),
        "added": [m.model_dump() for m in (added or [])],
        # Encrypted blobs on disk that failed to decrypt (rotated NOIR_CONV_KEY /
        # corruption) — the UI warns instead of letting files silently vanish.
        "unreadable": store.unreadable,
    }


def _preview(store, file_id: str) -> Response:
    got = store.open_original(file_id)
    if got is None:
        raise HTTPException(404, "no such file")
    name, content_type, data = got
    # inline so the browser renders PDFs/images in a preview pane; host-local.
    return Response(
        content=data,
        media_type=content_type or "application/octet-stream",
        headers={"Content-Disposition": f'inline; filename="{name}"'},
    )


# ---- project files -------------------------------------------------------
@app.get("/api/projects/{pid}/files")
def list_project_files(pid: str, space: UserSpace = Depends(user_space)) -> dict:
    return _files_payload(space.projects.files(pid))


@app.post("/api/projects/{pid}/files")
async def upload_project_files(
    pid: str, files: list[UploadFile], space: UserSpace = Depends(user_space)
) -> dict:
    return await _ingest(files, space.projects.files(pid))


@app.delete("/api/projects/{pid}/files/{file_id}")
def delete_project_file(
    pid: str, file_id: str, space: UserSpace = Depends(user_space)
) -> dict:
    store = space.projects.files(pid)
    if not store.remove(file_id):
        raise HTTPException(404, "no such file")
    return _files_payload(store)


@app.get("/api/projects/{pid}/files/{file_id}/preview")
def preview_project_file(
    pid: str, file_id: str, space: UserSpace = Depends(user_space)
) -> Response:
    return _preview(space.projects.files(pid), file_id)


# ---- conversation files --------------------------------------------------
@app.get("/api/conversations/{conv_id}/files")
def list_conv_files(conv_id: str, space: UserSpace = Depends(user_space)) -> dict:
    return _files_payload(space.conv_files(conv_id))


@app.post("/api/conversations/{conv_id}/files")
async def upload_conv_files(
    conv_id: str, files: list[UploadFile], space: UserSpace = Depends(user_space)
) -> dict:
    return await _ingest(files, space.conv_files(conv_id))


@app.delete("/api/conversations/{conv_id}/files/{file_id}")
def delete_conv_file(
    conv_id: str, file_id: str, space: UserSpace = Depends(user_space)
) -> dict:
    store = space.conv_files(conv_id)
    if not store.remove(file_id):
        raise HTTPException(404, "no such file")
    return _files_payload(store)


@app.get("/api/conversations/{conv_id}/files/{file_id}/preview")
def preview_conv_file(
    conv_id: str, file_id: str, space: UserSpace = Depends(user_space)
) -> Response:
    return _preview(space.conv_files(conv_id), file_id)


# ------------------------------------------------------------- projects
class ProjectRequest(BaseModel):
    name: str = ""


@app.get("/api/projects")
def list_projects(space: UserSpace = Depends(user_space)) -> list[dict]:
    return [m.model_dump() for m in space.projects.list()]


@app.post("/api/projects", dependencies=[Depends(check_origin)])
def create_project(req: ProjectRequest, space: UserSpace = Depends(user_space)) -> dict:
    return space.projects.create(req.name).model_dump()


@app.get("/api/projects/{pid}")
def get_project(pid: str, space: UserSpace = Depends(user_space)) -> dict:
    m = space.projects.get(pid)
    if m is None:
        raise HTTPException(404, "no such project")
    return m.model_dump()


class ProjectPatch(BaseModel):
    name: str | None = None


@app.patch("/api/projects/{pid}", dependencies=[Depends(check_origin)])
def patch_project(
    pid: str, req: ProjectPatch, space: UserSpace = Depends(user_space)
) -> dict:
    try:
        return space.projects.update(pid, req.name).model_dump()
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.delete("/api/projects/{pid}", dependencies=[Depends(check_origin)])
def delete_project(pid: str, space: UserSpace = Depends(user_space)) -> dict:
    # Unfile child conversations (they survive as loose chats), then drop the
    # project + its shared files.
    for m in space.conversations.list(project_id=pid):
        space.conversations.set_project(m.id, None)
    space.projects.delete(pid)
    return {"ok": True}


# -------------------------------------------------------------------- chat
# `check_origin` also guards /api/chat/consent. Having it on only ONE of the two
# is worse than having it on neither: chatting works perfectly while consent
# alone 403s (e.g. a host missing from NOIR_PUBLIC_ORIGIN), which presents as
# "the search dialog is broken" rather than "the origin is wrong".
@app.post("/api/chat", dependencies=[Depends(check_origin)])
def chat(
    req: ChatRequest,
    user: Session = Depends(current_user),
    space: UserSpace = Depends(user_space),
) -> StreamingResponse:
    # Per-user throttle before any work: protects the shared router quota.
    _chat_limiter.check(user.sub)
    if not req.task.strip():
        raise HTTPException(400, "empty task")
    if len(req.task) > MAX_TASK_CHARS:
        raise HTTPException(413, f"task exceeds {MAX_TASK_CHARS} characters")

    convs = space.conversations
    conv_id = req.conversation_id or convs.create(req.task, req.project_id).id
    # Resolve the conversation's project (its stored project_id is authoritative
    # for an existing chat) → shared project files.
    conv_meta = convs.meta(conv_id)
    project_id = conv_meta.project_id
    documents = space.doc_source(conv_id, project_id)
    # Build history from the encrypted store BEFORE recording this turn.
    prior = convs.load(conv_id)
    # First real message into a pre-created (empty) conversation: adopt the task
    # as the title so attach-before-send chats are not stuck on "New chat".
    if not prior and conv_meta.title == "New chat":
        convs.rename(conv_id, req.task)
    history = [Message(role=r.role, content=r.content) for r in prior]
    # Resolve attached file IDs to display metadata so the user turn carries its
    # file chips (host-local lookup, no egress). Unknown IDs are dropped.
    attached = []
    if req.file_ids:
        conv_store = space.conv_files(conv_id)
        by_id = {m.id: m for m in conv_store.documents}
        attached = [by_id[fid] for fid in req.file_ids if fid in by_id]
    convs.append(
        conv_id, TurnRecord(role="user", content=req.task, files=attached)
    )

    events: queue.Queue = queue.Queue()
    holder: dict = {}

    def work() -> None:
        try:
            def on_step(rec: StepRecord) -> None:
                events.put(
                    {
                        "type": "status",
                        "step": rec.step,
                        "text": (
                            f"step {rec.step} · {rec.mode} · {rec.action_kind} · "
                            f"{rec.router_calls} router call(s) · "
                            f"{rec.usage.total_tokens} tokens"
                        ),
                    }
                )

            def on_token(text: str) -> None:
                # Incremental visible-answer text. Counts/timings only elsewhere;
                # this is the answer the user is already entitled to see, streamed
                # as the router produces it — no new exposure (CLAUDE.md §2).
                events.put({"type": "token", "text": text})

            def on_reasoning(step: int, text: str) -> None:
                # Incremental thinking-trace text for live LOCAL display only
                # (CLAUDE.md §2.4): streamed over the same-origin localhost bridge
                # exactly like answer tokens, never logged or transmitted. The UI
                # keeps it collapsed behind a "Thinking" button by default.
                events.put({"type": "reasoning", "step": step, "text": text})

            def on_phase(step: int, phase: str) -> None:
                # The loop phase a step is entering ("decide"/"search"/"read"/
                # "answer") — drives the UI's live status label. Telemetry-safe
                # (no content).
                events.put({"type": "phase", "step": step, "phase": phase})

            def on_consent(creq: ConsentRequest) -> ConsentDecision:
                # Human-in-the-loop egress gate: park this episode thread until
                # the user approves (or edits, or declines) the search query.
                # Standing consent for the conversation skips the dialog. The
                # composer's auto-search toggle (req.auto_consent) and a prior
                # in-dialog "auto-consent" tick (the _auto_consent set) are
                # equivalent here: either one auto-approves without prompting.
                if req.auto_consent or conv_id in _auto_consent:
                    if req.auto_consent:
                        _auto_consent.add(conv_id)
                    return ConsentDecision(approved=True, query=creq.query, auto=True)
                decision = await_consent(creq, sub=user.sub, emit=events.put)
                if decision.approved and decision.auto:
                    _auto_consent.add(conv_id)
                return decision

            holder["rep"] = runner.run_episode(
                req.task,
                space=space,
                history=history,
                documents=documents,
                on_step=on_step,
                on_token=on_token,
                on_reasoning=on_reasoning,
                on_phase=on_phase,
                on_consent=on_consent,
                mode=req.mode,
                # Files the user attached to THIS turn: the strongest signal
                # that the turn is about them (docs/document-context-plan.md).
                # Previously this was resolved for display chips only and
                # thrown away before retrieval, so an old upload and a
                # just-attached one were indistinguishable to the loop.
                attached_files=[m.name for m in attached],
                evaluate=False,  # no LLM-judge call on the live path
            )
        except openai.APIStatusError as exc:
            # The router (or its gateway) returned an HTTP error. Surface a clean,
            # legible message instead of dumping a raw gateway HTML body. A 5xx is
            # an upstream outage the user can simply retry; a 4xx is config/auth.
            status = exc.status_code
            if status in (502, 503, 504):
                holder["err"] = (
                    f"The Neural Crypto router is temporarily unavailable "
                    f"(HTTP {status}). The request was retried automatically; "
                    "please try again shortly."
                )
            elif status in (401, 403):
                holder["err"] = f"The Neural Crypto router rejected the API key (HTTP {status})."
            else:
                holder["err"] = f"The Neural Crypto router returned an error (HTTP {status})."
        except Exception as exc:  # noqa: BLE001 — report to client, never leak content
            # Do NOT surface the exception text to the browser: it can carry
            # filesystem paths, hostnames, or library internals. Log it server-side
            # (type only — never content) against a correlation id the user can
            # quote, and hand the client an opaque message.
            error_id = uuid.uuid4().hex[:8]
            log.exception("chat episode failed [%s] (%s)", error_id, type(exc).__name__)
            holder["err"] = (
                "The request could not be completed due to an internal error "
                f"(ref {error_id}). Please try again."
            )
        finally:
            events.put(None)

    threading.Thread(target=work, daemon=True).start()

    def stream():
        yield json.dumps(
            {"type": "start", "conversation_id": conv_id, "pad": STREAM_PAD}
        ) + "\n"
        while True:
            try:
                item = events.get(timeout=STREAM_HEARTBEAT_S)
            except queue.Empty:
                # Nothing to report yet — emit a contentless keepalive so the
                # bytes keep moving (see STREAM_HEARTBEAT_S). Clients ignore
                # unknown event types.
                yield json.dumps({"type": "heartbeat"}) + "\n"
                continue
            if item is None:
                break
            yield json.dumps(item) + "\n"

        if "err" in holder:
            yield json.dumps({"type": "error", "message": holder["err"]}) + "\n"
            return

        rep = holder["rep"]
        meta = _meta_line(rep)
        convs.append(
            conv_id,
            TurnRecord(
                role="assistant",
                content=rep.result.answer,
                traces=rep.result.traces,
                doc_chunks=rep.result.doc_chunks,
                meta=meta,
            ),
        )
        yield json.dumps(
            {
                "type": "final",
                "conversation_id": conv_id,
                "answer": rep.result.answer,
                "meta": meta,
                "mode": rep.mode,
                "traces": [_trace_dict(t) for t in rep.result.traces],
                "doc_chunks": [c.model_dump() for c in rep.result.doc_chunks],
                "gate_decisions": rep.gate_decisions,
            }
        ) + "\n"

    # Anti-buffering headers. The consent dialog exists only if a ~200-byte
    # NDJSON line reaches JS *while the episode is parked*, so any intermediary
    # that accumulates the response defeats the feature outright (and looks like
    # an unexplained hang). `no-transform` tells proxies not to recompress or
    # rebuffer; `X-Accel-Buffering: no` is nginx's opt-out. Host-local headers
    # only — no content, no new destination.
    return StreamingResponse(
        stream(),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache, no-store, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


class ConsentResponse(BaseModel):
    pending_id: str
    approved: bool
    query: str = ""
    auto: bool = False
    # The instance that issued this prompt, echoed back from the consent event
    # so a decision routed elsewhere reports the routing problem instead of a
    # bare 404. Optional: older clients simply omit it.
    instance: str | None = None


@app.get("/api/chat/pending")
def chat_pending(user: Session = Depends(current_user)) -> dict:
    """The caller's outstanding search-consent prompt, if any.

    A poll fallback for the stream event: consent used to depend on a single
    ~200-byte NDJSON line arriving on an open response while the episode was
    parked, with no retry and no second path. When that line did not arrive
    (WebKit buffering, a proxy, a dropped connection) the feature was simply
    dead and the turn looked hung. Polling this route degrades that to "the
    dialog appears a couple of seconds late".

    Host-local and read-only: it returns the prompt the server already composed
    for this user, so it adds no exposure (CLAUDE.md §2)."""
    with _pending_lock:
        mine = [s for s in _pending_consent.values() if s["sub"] == user.sub]
        oldest = min(mine, key=lambda s: s["created"], default=None)
        payload = dict(oldest["payload"]) if oldest else None
    return {"pending": payload, "instance": INSTANCE_ID}


class ConsentAck(BaseModel):
    pending_id: str


@app.post("/api/chat/consent/ack", dependencies=[Depends(check_origin)])
def chat_consent_ack(req: ConsentAck, user: Session = Depends(current_user)) -> dict:
    """The browser is now showing this prompt to a human.

    Starts the real decision window (see CONSENT_ACK_TIMEOUT_S). Unacknowledged
    prompts are abandoned in seconds rather than parking the episode for a full
    minute of dead air nobody can end. Unknown/foreign ids are a no-op — an ack
    is a hint, never an authorization."""
    with _pending_lock:
        slot = _pending_consent.get(req.pending_id)
        if slot is not None and slot["sub"] == user.sub:
            slot["ack"].set()
    return {"ok": True}


@app.post("/api/chat/consent", dependencies=[Depends(check_origin)])
def chat_consent(req: ConsentResponse, user: Session = Depends(current_user)) -> dict:
    """Answer a pending search-consent prompt. Wakes the parked episode thread
    with the user's decision (approve/decline + possibly-edited query). Only the
    user who owns the pending request may answer it."""
    with _pending_lock:
        slot = _pending_consent.get(req.pending_id)
        if slot is None:
            # Name the load-balancer case rather than reporting it as a timeout:
            # the parked episode lives in ONE process, so a decision routed to a
            # different instance can never reach it, no matter how fast the user
            # clicked (docs/safari-consent-plan.md §0-REV).
            if req.instance and req.instance != INSTANCE_ID:
                raise HTTPException(409, (
                    "this decision reached a different server instance than the one "
                    "running your request — the deployment is load-balancing across "
                    "more than one backend, which search consent does not support"
                ))
            raise HTTPException(404, "no such pending consent (it may have timed out)")
        if slot["sub"] != user.sub:
            raise HTTPException(403, "not your consent request")
        slot["decision"] = ConsentDecision(
            approved=req.approved, query=req.query, auto=req.auto
        )
        slot["event"].set()
    return {"ok": True}


# ----------------------------------------------------------- static SPA
# Registered last so /api/* always wins. html=True serves index.html for any
# unmatched path (SPA client-side routing). Mount only if a build exists.
#
# Cache discipline: Vite emits content-hashed asset filenames (index-<hash>.js),
# so those are safe to cache immutably. But index.html references the current
# hashes by name — if the BROWSER caches index.html, a new build is never picked
# up (the user keeps running stale JS even after a refresh). So we serve HTML and
# other unhashed entry files with `no-cache` (revalidate every load) while
# letting the hashed /assets/* cache forever. This is what stops a deployed fix
# from being invisible behind a stale bundle.
class _SPAStatics(StaticFiles):
    async def get_response(self, path: str, scope):  # type: ignore[override]
        response = await super().get_response(path, scope)
        if path == "." or path.endswith(".html"):
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
        elif path.startswith("assets/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


if SPA_DIST.is_dir():
    app.mount("/", _SPAStatics(directory=str(SPA_DIST), html=True), name="spa")
