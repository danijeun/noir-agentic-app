# Running the NOIR Agentic Demo in Docker

A self-contained way to share the demo with teammates. The image bundles the
Python FastAPI bridge **and** the pre-built React/assistant-ui SPA; teammates
just need Docker. No secrets are baked into the image — each person supplies
their own keys (or runs the keyless stub).

## Quick start (no secrets, stub backend)

```bash
docker compose up --build
# then open http://127.0.0.1:8000
```

This boots with `NOIR_BACKEND=stub` and auth disabled, so you see the UI and the
agent loop immediately with zero configuration. The published port is bound to
`127.0.0.1` only, keeping the demo host-local (same-origin, no third-party
hosts) — the egress allowlist in `egress.py` is unchanged inside the container.

## Live demo (real Neural Crypto router)

1. Create a `.env` next to `docker-compose.yml` (copy from `.env.example`):

   ```bash
   cp .env.example .env
   ```

2. Set at least:

   ```ini
   NOIR_BACKEND=router
   NOIR_API_KEY=sk_live_...        # your OppyAI key
   BRAVE_API_KEY=...               # optional, enables gated web search
   ```

3. (Recommended) Pin a stable conversation-encryption key so history survives
   restarts — the container has no writable `.env` to auto-persist one into:

   ```bash
   python -c "from cryptography.fernet import Fernet; print('NOIR_CONV_KEY=' + Fernet.generate_key().decode())" >> .env
   ```

4. Rebuild/run:

   ```bash
   docker compose up --build
   ```

> Privacy note: the hosted `api.oppyai.com` router sees plaintext. For a
> privacy-faithful demo, point `NOIR_BASE_URL` at a self-deployed router (see
> `../CLAUDE.md` §2). The container only adds approved egress — router, Brave,
> and (auth only) Google JWKS.

## Auth enabled (per-user encrypted data)

Set `NOIR_AUTH_ENABLED=true` in `.env`. When auth is on, the app **refuses to
auto-generate** Fernet keys (a silently-minted key would make encrypted data
unreadable on the next restart), so you must provide them explicitly:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"  # run 3x
# put the values in .env:
NOIR_AUTH_USERS_KEY=...
NOIR_AUTH_SESSION_KEY=...
NOIR_CONV_KEY=...
```

For Google sign-in, also set `NOIR_AUTH_GOOGLE_CLIENT_ID` / `_SECRET` and add
`http://localhost:8000` as an authorized origin (see `README.md`).

## Data persistence

Two named volumes hold the host-local, Fernet-encrypted stores:

| Volume          | Mount point                | Contents                          |
| --------------- | -------------------------- | --------------------------------- |
| `conversations` | `/app/conversations_store` | encrypted conversation history    |
| `auth`          | `/app/auth_store`          | encrypted credentials (auth mode) |

They survive `docker compose up --build`. Remove with `docker compose down -v`
(wipes all stored data). Note: encrypted data is only readable if the matching
`NOIR_CONV_KEY` / `NOIR_AUTH_*_KEY` from `.env` stays the same across restarts.

## Sharing the image without source

The default path (`docker compose up --build`) requires the repo. To ship a
prebuilt image instead:

```bash
docker compose build
docker save noir-agentic-demo-noir-demo:latest | gzip > noir-demo.tar.gz
# teammate:
docker load < noir-demo.tar.gz
docker run --rm -p 127.0.0.1:8000:8000 noir-agentic-demo-noir-demo:latest
```

The image is secret-free, but still treat it as internal.

## Running the test suite in the image

Backend tests (incl. the egress keystone) aren't in the runtime image by
default. Build the test variant:

```bash
docker build --build-arg INSTALL_EXTRAS="web,docs,dev" -t noir-demo:test .
docker run --rm noir-demo:test pytest
```
