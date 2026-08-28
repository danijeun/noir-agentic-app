# NOIR Agentic Layer — Demo

Privacy-preserving agentic layer over the OppyAI Neural Crypto API.
See `../CLAUDE.md` for the authoritative spec and privacy rules.

## Setup
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev,web,docs]"
cp .env.example .env   # fill in NOIR_API_KEY, BRAVE_API_KEY
```

## Run
```bash
pytest                                        # backend tests incl. the egress keystone
NOIR_BACKEND=router python scripts/smoke_router.py   # live API check
python -m noir_agentic_demo.eval.run --backend stub  # offline eval

# Demo UI — React + assistant-ui SPA served by the FastAPI bridge:
(cd web && npm install && npm run build)             # build the SPA once
uvicorn noir_agentic_demo.api.server:app --host 127.0.0.1 --port 8000
# then open http://127.0.0.1:8000
```
The UI is localhost-only and same-origin: the browser talks only to the bridge,
which routes every model call through the Neural Crypto router. No third-party
hosts, no Assistant Cloud — the egress guard remains the keystone.

## Authentication — optional

By default (`NOIR_AUTH_ENABLED=false`) the bridge runs as a single local user.
Enable auth to give **each user their own private, encrypted conversations and
uploaded documents** (partitioned by `sub` under `conversations_store/<sub>/`).
Two sign-in methods are supported and can run together:

### Email / password (host-local — no email is ever sent)

Set `NOIR_AUTH_ENABLED=true` and it just works; `NOIR_AUTH_USERS_KEY` is
auto-generated on first run (provision it durably for a real deployment).
Credentials live in one Fernet-encrypted file (`auth_store/users.json.enc`),
passwords hashed with scrypt. This adds **zero new egress** (egress option A):
email verification and password reset use opaque tokens shown in the UI rather
than emailed, so the egress allowlist keystone is untouched. Accounts can change
their password or delete themselves (purging all their host-local data) from the
in-app account panel.

### Google OAuth — optional, alongside email/password

The flow is Authorization Code + **PKCE** done in the browser (public client, no
client secret). The browser obtains a Google ID token and POSTs it to the
bridge, which verifies it against Google's **public** signing keys (the only
new, auth-only egress host — see `egress.GOOGLE_JWKS_HOST`) and sets an
encrypted, HttpOnly session cookie. No prompt or conversation content is ever
sent to Google.

**Google Cloud setup (one-time):**
1. Create an **OAuth 2.0 Client ID** of type **Web application**.
2. Authorized JavaScript origins: `http://localhost:8000` (and `http://localhost:5173` for `vite dev`).
3. Authorized redirect URIs: `http://localhost:8000/` (and `http://localhost:5173/`).
4. Copy the client ID into `.env`:
```bash
NOIR_AUTH_ENABLED=true
NOIR_AUTH_GOOGLE_CLIENT_ID=<your-id>.apps.googleusercontent.com
# NOIR_AUTH_SESSION_KEY is auto-generated and appended to .env on first run.
# Set NOIR_AUTH_COOKIE_SECURE=true when serving behind real TLS.
```
v1 accepts **any** Google account. Restricting to a Workspace domain (tenant)
is a small change in `auth/google.py`.

## Chat features & data

The UI supports multi-conversation history (create/switch/delete/search),
streaming answers with stop / regenerate / edit-and-resend, copy + export-as-
markdown, file attachments with a host-local **document manager** (list/remove),
and **import/export** of a conversation as JSON (host-local backup — the browser
saves/loads the file; nothing is transmitted off-host). Conversations are stored
**Fernet-encrypted at rest** and partitioned per user.

Auth routes are hardened with a CSRF **origin check** and a per-IP credential
**rate limit** (`api/guards.py`) — both host-local, counts-only, no new egress.

## Layout
`model_client/` router adapter + stub · `loop/` ReAct controller ·
`mode_router/` chat/thinking/search presets · `memory/` shared text utils
(redact/tokenize/Jaccard) · `documents/` local PDF/file ingest
(extract → chunk → Jaccard retrieval) · `tools/` gates + Brave · `quarantine/`
dual-LLM data framing · `eval/` pilot tasks + LLM-judge · `api/` FastAPI bridge ·
`web/` React + assistant-ui SPA · `demo/explainer.py` privacy-explainer copy ·
`auth/` Google + host-local email/password identities · `api/guards.py` CSRF +
rate-limit · `egress.py` socket allowlist (runtime + autouse in tests).

## Report figures
The technical report's "Using the Application" section is illustrated with scripted
screenshots. Re-run these after any UI change, or the figures go stale:
```bash
~/.venvs/noir-demo/bin/python scripts/capture_ui.py   # offline: stub backend, temp stores
~/.venvs/noir-demo/bin/python scripts/annotate_ui.py  # call-outs, trim, print sizing
python3 scripts/figure_widths.py docs/technical-report.md  # size figures by height
./docs/build_report.sh                                # pandoc -> style_tables.py -> xelatex
```
