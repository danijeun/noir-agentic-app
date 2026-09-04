<div align="center">

# NOIR Agentic Layer

**An autonomous AI agent that reasons, searches, and remembers — without ever giving the cloud your plaintext.**

[![CI](https://github.com/danijeun/noir-agentic-app/actions/workflows/ci.yml/badge.svg)](https://github.com/danijeun/noir-agentic-app/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![React 19](https://img.shields.io/badge/react-19-61dafb.svg)](https://react.dev/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Egress: allowlisted](https://img.shields.io/badge/egress-allowlisted-6f42c1.svg)](docs/ARCHITECTURE.md#the-egress-guard)

[Architecture](docs/ARCHITECTURE.md) · [Technical report](docs/technical-report.md) · [Walkthrough](docs/agentic-layer.md) · [Docs index](docs/README.md)

</div>

---

## Why this exists

Using a hosted language model means handing its operator your plaintext — your documents,
your questions, the shape of your work.

**NOIR** (NJIT, Phan et al., *USENIX Security 2026*) removes that trade-off. It splits the
model: an encoder/decoder runs on infrastructure you control, while the expensive core runs
in the cloud and sees only IND-protected embeddings. The cloud does the work and stays
structurally blind. OppyAI ships this as the **Neural Crypto API**.

That solves the *model call*. It does not give you an **agent** — and agents are where
privacy usually dies. An agent searches the web, reads your files, remembers across
sessions, and calls tools. None of those are covered by encrypting the inference step.

**This project is the missing layer.** A full agentic system — ReAct reasoning, gated web
search, on-host document retrieval, encrypted multi-user memory, a streaming chat UI —
built so that the privacy boundary underneath it stays exactly as strong as it was.

The claim is not a promise in a README. It is a **socket-level allowlist asserted by the
test suite on every commit**: if any code anywhere opens a connection to a host outside the
approved set, the build fails.

## What it does

- **Reasons in an explicit ReAct loop** — reason → act → observe, bounded by a step limit
  and a managed token budget. Written out in full, not delegated to a framework, so the
  privacy properties are auditable.
- **Searches the web through six gates** — necessity check, hard sensitivity scan, human
  consent, query minimization, a zero-data-retention provider, then dual-LLM quarantine of
  everything that comes back.
- **Resists prompt injection by construction** — retrieved text enters under the CaMeL
  discipline: it may be summarized, but it can never trigger an action. A malicious page
  cannot instruct the agent.
- **Grounds answers in your documents, on your machine** — PDF, DOCX, text, and code are
  extracted, chunked, and BM25-ranked entirely host-local. Zero new egress.
- **Remembers privately** — conversations and projects are Fernet-encrypted at rest and
  partitioned per user. Nothing syncs anywhere.
- **Streams its thinking** — a live reasoning panel, stop / regenerate / edit-and-resend,
  markdown and math rendering, drag-and-drop attachments.

## Architecture at a glance

```
┌────────────────────────────────────────────────────────────┐
│ TRUST BUBBLE — your infrastructure                         │
│                                                            │
│   Agentic layer  ────────▶  Neural Crypto router           │
│   (this repo)               θe encoder / θd decoder        │
│   loop · gates                          │                  │
│   quarantine · docs                     │ mTLS             │
│   encrypted store                       │ IND embeddings   │
└───────────┬─────────────────────────────┼──────────────────┘
            │ gated, minimized,           ▼
            │ consented query    ┌──────────────────────┐
            ▼                    │ BLIND CLOUD          │
   ┌──────────────────┐          │ core θm — sees only  │
   │ Brave Search ZDR │          │ embeddings           │
   └──────────────────┘          └──────────────────────┘
```

Four invariants hold the design together, each enforced by tests rather than convention:
all model traffic goes through one adapter; the egress allowlist is the complete set of
reachable hosts; agent state never leaves the host; telemetry counts and times but never
logs content.

Full detail in **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

## Quick start

Runs fully offline against a stub backend — no API key, no network.

```bash
git clone https://github.com/danijeun/noir-agentic-app.git
cd noir-agentic-app

python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,web,docs]"

cp .env.example .env          # defaults to NOIR_BACKEND=stub

pytest                        # full suite, including the egress keystone

(cd web && npm install && npm run build)
uvicorn noir_agentic_demo.api.server:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>.

To run against the live Neural Crypto API, set `NOIR_API_KEY` and `NOIR_BACKEND=router`
in `.env`. Web search additionally needs `BRAVE_API_KEY`.

```bash
NOIR_BACKEND=router python scripts/smoke_router.py   # verify connectivity
```

Docker: see **[DOCKER.md](DOCKER.md)**.

### Configuration

Every option is documented inline in [`.env.example`](.env.example). The ones that matter:

| Variable | Default | Purpose |
| --- | --- | --- |
| `NOIR_BACKEND` | `stub` | `stub` for offline development, `router` for live calls |
| `NOIR_BASE_URL` | `https://api.oppyai.com/v1` | Hosted router, or your self-deployed one |
| `NOIR_API_KEY` | — | Neural Crypto API key |
| `BRAVE_API_KEY` | — | Enables the gated search tool |
| `NOIR_AUTH_ENABLED` | `false` | Multi-user mode with per-user encrypted storage |
| `NOIR_CONV_KEY` | auto | Fernet key for the conversation store — **set it durably**, or encrypted conversations are lost on restart |

> **Privacy note.** The hosted `api.oppyai.com` router is convenient, but OppyAI's router
> then sees your plaintext. For a genuinely faithful privacy boundary, self-deploy the
> router container on your own GPU host and point `NOIR_BASE_URL` at it — plaintext then
> never leaves your infrastructure. This distinction is stated rather than glossed over.

## Authentication

Optional. With `NOIR_AUTH_ENABLED=false` the bridge runs as a single local user.

**Email / password** is host-local and adds **zero egress** — verification and reset use
opaque tokens shown in the UI rather than emailed. Credentials live in one Fernet-encrypted
file with scrypt-hashed passwords.

**Google OAuth** is optional and runs alongside it, using Authorization Code + PKCE. The
server verifies ID tokens against Google's *public* signing keys — the only auth-only
egress hosts, carrying public keys in and nothing out. No prompt or conversation content
ever reaches Google. Setup steps are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and
[`.env.example`](.env.example).

Auth routes are hardened with a CSRF origin check and a per-IP credential rate limit
(`api/guards.py`) — both host-local, counts only.

## Project layout

```
noir_agentic_demo/     Python package
├── egress.py          Socket allowlist — the keystone
├── loop/              ReAct controller, prompts, parser, context budget
├── model_client/      Router adapter + offline stub, retry policy
├── tools/             Necessity + sensitivity gates, Brave adapter
├── quarantine/        Dual-LLM framing for untrusted text
├── documents/         Host-local ingest: extract → chunk → rank
├── conversations/     Fernet-encrypted, per-user stores
├── auth/              Google OIDC + host-local identities
└── api/               FastAPI bridge, CSRF + rate-limit guards

web/                   React 19 + assistant-ui SPA (Vite, Tailwind v4)
tests/                 21 suites, egress guard autouse throughout
eval/                  Benchmark harness, stage profiler, search evaluation
docs/                  Architecture, technical report, engineering notes
```

## Testing

```bash
pytest                                   # backend
(cd web && npm test)                     # web unit tests
python eval/benchmark.py                 # 25-case benchmark, 9 categories
```

The suite runs entirely against the stub backend, so it needs no key and no network. The
egress guard is autouse across every test — a stray network call fails the build rather
than shipping.

## Status

A working research demo, not a production service. The
[public launch note](docs/notes/public-launch-plan.md) is candid about the gap: single
worker, local state, and no abuse controls on shared keys.

Known upstream issue: the router's native function-calling regressed
(`tool_choice=auto` → HTTP 502, decoder missing a tool-call parser), so the app runs the
prompted-parse path by default. Native is available behind `NOIR_NATIVE_TOOLS=1` and
`scripts/diagnose_tool_502.py` re-checks it.

## Documentation

| | |
| --- | --- |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Trust zones, request lifecycle, package map — start here |
| [technical-report.md](docs/technical-report.md) | Formal report: design obligations and decision rationale |
| [agentic-layer.md](docs/agentic-layer.md) | Long-form walkthrough of the running system |
| [benchmark-and-reinforcement.md](docs/benchmark-and-reinforcement.md) | Benchmark harness, results, ranked next steps |
| [docs/notes/](docs/notes/) | Engineering journal — the reasoning behind each change |

## Acknowledgements

Built on the **OppyAI Neural Crypto API**, the productized form of **NOIR** (NJIT,
Phan et al., *USENIX Security 2026*, arXiv 2601.16354). The quarantine design follows the
**CaMeL** dual-LLM pattern. This repository implements the agentic layer only — none of
NOIR's cryptography or model split.

## License

[MIT](LICENSE)
