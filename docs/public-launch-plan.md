# Public Launch Plan — NOIR Agentic Layer

> Deep-research assessment (2026-07-21): what this app *is* today, and what must be
> built/decided before it can be published so **anyone on the public internet** can
> sign up and use it. Grounded in the current code, `CLAUDE.md`, and the deployment
> files (`docker-compose.prod.yml`, `.env.example`, `api/guards.py`).

---

## 0. TL;DR

The app is a **well-engineered single-box demo**, not yet a public product. The core
agentic loop, privacy boundary, per-user encryption, auth, rate limits, and body caps
are already in good shape (220 backend tests). The gap to "everyone can use it" is not
the agent — it's **five things**: (1) a genuine **privacy story** for a public router,
(2) **cost/abuse control** on shared paid keys, (3) **horizontal-scale architecture**
(today it is hard-locked to one worker with in-memory state and local-disk stores),
(4) **operational + legal readiness** (TLS, domain, backups, ToS/privacy policy,
account email), and (5) **secrets hygiene** — there is a live SSH private key and a
populated `.env` sitting in the working tree right now.

Treat this as a ~4–8 week hardening effort, front-loaded by two *decisions* only the
project owner can make (§1, §2).

---

## 1. The load-bearing decision: which router does the public hit?

This is the whole product thesis and must be settled first.

- **CLAUDE.md §2.6 is explicit:** a *privacy-faithful* deployment must run the router
  **self-deployed** (customer-side), so plaintext never leaves the host except as IND
  embeddings. The hosted `api.oppyai.com` router **sees plaintext**.
- Today the app defaults to the **hosted** router. If you publish on the hosted router,
  every public user's prompts are visible to OppyAI — which **contradicts the one thing
  this app is meant to demonstrate.** That is fine for a *labeled convenience demo* but
  not for a product that tells users it is privacy-preserving.

**Decision required (pick one, and say it in the UI):**
- **(a) Honest demo:** publish on the hosted router, but the trust banner must state
  plainly "in this hosted demo, OppyAI's router sees your text." (The code already has
  `trust_banner()` / `ZONES` scaffolding for this — wire it to say so unambiguously.)
- **(b) True product:** stand up a **self-deployed router** on your own GPU host
  (Deployment doc: 16+ vCPU, 64GB+ RAM, NVIDIA GPU, CUDA 12.8+, mTLS to the core) and
  point `NOIR_BASE_URL` at it. This is the only configuration that lets you market
  privacy honestly to the public. It also changes your cost model (you run the GPU).

Everything downstream (cost, scale, legal claims) depends on this answer.

---

## 2. Cost, quota & abuse control (currently absent — highest product risk)

Right now **one shared `NOIR_API_KEY` and one `BRAVE_API_KEY`** serve all users. On a
public URL that means **every stranger spends the owner's money and quota**, with no
ceiling. This is the single most dangerous gap for a public launch.

What exists: a per-user chat rate limiter (`_chat_limiter`, 30/60s, in-memory) and a
per-IP auth limiter. That blunts runaway loops but does **not** cap spend, does not
survive a restart, and does not survive multiple workers.

Must build:
- **Per-user quotas** (daily/monthly message + search budgets), persisted, enforced
  server-side. Brave charges per query — searches especially need a hard cap.
- **Global spend circuit-breaker**: kill switch when daily token/search spend crosses a
  threshold, so a viral spike or abuse can't run up an unbounded bill.
- **Abuse controls**: sign-up friction (email verification that actually verifies —
  see §4), disposable-email blocking, optional CAPTCHA on signup/login, bot detection.
- **Distributed rate limiting** (Redis) once you have >1 worker — the in-memory limiter
  is per-process and useless behind a load balancer.
- **Content safety**: a public LLM endpoint will be asked to produce harmful content.
  Decide on a moderation policy and (if needed) a pre/post filter. Note this must
  respect the egress rules — no shipping prompts to a third-party moderation API without
  a §2 decision; prefer an on-host classifier or the router itself.

---

## 3. Architecture: the single-worker / local-state ceiling

The app is **hard-coded to one uvicorn worker** and the prod compose comments say so
explicitly ("do NOT add workers"). The reasons are structural, and each is a scaling
blocker:

| Process-local state | Where | Why it blocks multi-worker/multi-box |
|---|---|---|
| Pending search consent | `_pending_consent` + `threading.Event` in `server.py` | A consent reply must land on the *same process* that parked the episode. |
| Auto-consent set | `_auto_consent` | Per-process; resets on restart, diverges across workers. |
| Per-user space cache | `Runner._spaces` LRU (in-memory) | Fine as a cache, but implies sticky routing. |
| Rate limiters | `RateLimiter` (in-memory dict) | Per-process; no shared view of a user's usage. |
| Encrypted stores | `conversations_store/<sub>/*.enc` on **local disk** | No shared storage → can't run two boxes; no durability/backup story. |

**Consequences for "everyone can use it":**
- You cannot horizontally scale behind a normal load balancer without **sticky sessions**
  or a redesign.
- All user data lives on one box's disk. If that box dies, **everything is gone** — there
  is no backup, replication, or object storage.
- The consent + streaming model assumes long-lived in-process threads; that caps
  concurrency at whatever one worker + one box can handle.

**Options (in rising order of effort):**
1. **Vertical only (fastest to ship):** stay single-box, single-worker, add automated
   encrypted backups (§5) and honest concurrency limits (`--limit-concurrency` already
   set). Good for a "public beta, capped users." Accept the ceiling.
2. **Externalize state:** move consent coordination + rate limits to **Redis**
   (pub/sub for consent wakeups), move rate limiting to a shared store, and move the
   encrypted stores to a **shared filesystem or object store (S3)** or a **database**.
   Then you can run N workers / N boxes behind a plain LB.
3. **Full re-platform:** Postgres for conversations/projects/users (encrypted columns),
   S3 for file blobs, Redis for coordination, stateless workers. This is the "real SaaS"
   shape but is the largest change and should only follow product validation.

Recommendation: ship on **(1)** for a gated public beta, design toward **(2)**.

---

## 4. Authentication & accounts for the public

Solid foundation already: Google OAuth (PKCE + confidential exchange), host-local
email/password (scrypt, encrypted store), session cookies with a revocation
generation, CSRF origin check, account deletion that purges data. Gaps for public use:

- **No real email channel.** Email verification and password reset use tokens *shown in
  the UI* (egress option A). On a public deployment `is_public_deployment()` already
  *disables* the reset-token disclosure — which means **a public user who forgets their
  password is locked out** (only an authenticated change-password works). For a public
  product you need a real transactional email path (verify + reset). That is a **new
  egress** (SMTP/provider) and therefore requires a **CLAUDE.md §2 decision + an update
  to the egress allowlist** (add the mail host). This is a genuine tension with the
  privacy keystone — resolve it deliberately, and keep prompt/conversation content out
  of email entirely (verification links only).
- **Email verification isn't enforced** as a gate to use. Decide whether unverified
  accounts can chat (abuse vector) or are limited.
- **Google OAuth prod config**: the README's redirect URIs are all `localhost`. Public
  launch needs the real origin registered, the OAuth consent screen **verified** by
  Google (unverified apps cap at 100 users and show a scary screen), and
  `NOIR_AUTH_COOKIE_SECURE=true`.
- **Session store** is disk-backed (`sessions.json.enc`) — same single-box constraint
  as §3; move to Redis/DB when you scale out.

---

## 5. Operations, reliability & data durability

- **TLS + domain**: the app serves plain HTTP and expects a fronting reverse proxy
  (`NOIR_PUBLIC_ORIGIN`, `--proxy-headers`, `--forwarded-allow-ips`). For public launch:
  register a domain, terminate TLS (Caddy/nginx/Cloudflare), set `cookie_secure=true`,
  lock the app's port to the proxy source (the prod compose warns about this).
- **Backups**: none today. The encrypted stores + the Fernet keys (`NOIR_CONV_KEY`,
  `NOIR_AUTH_*_KEY`) are the crown jewels. Need automated, encrypted, off-box backups
  **and** a documented key-custody plan — losing `NOIR_CONV_KEY` makes every
  conversation permanently unreadable (the code already refuses to auto-mint it in prod,
  good). Test a restore.
- **Monitoring/observability**: `CLAUDE.md` mandates OpenTelemetry (counts/timings only,
  never content). Wire real metrics + uptime alerting + a health dashboard. The
  `/api/health` router probe exists; add external synthetic checks.
- **Error tracking**: chat errors are logged with an opaque `ref` id (good, no content
  leak). Add a server-side error aggregator that honors the no-content rule (Sentry with
  scrubbing, or self-hosted) — must not exfiltrate prompts, so scrub aggressively or
  keep on-host.
- **Graceful degradation**: the app already surfaces router 5xx cleanly and boots even
  if the router is down. Extend to Brave outages and quota-exhaustion messages.
- **CI/CD**: 220 tests exist but there's no CI config in the tree. Add GitHub Actions
  (pytest incl. the egress keystone test, web build, web tests) gating deploys.

---

## 6. Legal, privacy & compliance (mandatory for a public service handling user data)

Collecting emails, Google `sub`s, and storing personal conversations from the public
triggers real obligations:

- **Privacy Policy** + **Terms of Service** (what's stored, where, the honest router
  disclosure from §1, third parties: Google auth, Brave search, OppyAI core).
- **GDPR/CCPA**: right to access + delete. Account deletion already purges host-local
  data (`runner.purge_user`) — good; document it and add data export (the per-conversation
  export exists; add a full-account export).
- **Cookie/consent notice** for the session cookie (functional, likely exempt, but state
  it).
- **Brave data-retention disclosure** is already surfaced in the consent modal (90-day
  retention) — reuse that copy in the privacy policy.
- **Sub-processor list** and a security contact / responsible-disclosure page.
- **Age gating / acceptable-use policy** for a public LLM.

---

## 7. Secrets hygiene — act before any publish (found in the tree today)

- **A live OpenSSH private key is sitting in plaintext at `/mnt/c/Users/Usuario/noir/
  oppyai_aws`** (the AWS box key). It is *outside* the git repo (the repo root is
  `noir-agentic-demo/`, so it isn't committed) — but it is unencrypted on disk. **Rotate
  it and move it to a secret store / `~/.ssh` with `600` perms.** Never let it near the
  repo or an image.
- A populated **`.env` with real keys** exists in the working tree (`NOIR_API_KEY`,
  `BRAVE_API_KEY`, `NOIR_AUTH_GOOGLE_CLIENT_SECRET`, all the Fernet keys). It is correctly
  `.gitignore`d and not tracked — keep it that way; for prod, inject secrets via the
  orchestrator's secret store, not a file baked into an image (the Dockerfile already
  bakes nothing — good).
- Add a **pre-commit secret scanner** (gitleaks/trufflehog) so a key can never be
  committed.
- Confirm the egress allowlist test stays green in CI — it is the privacy keystone.

---

## 8. Product/UX polish for strangers (vs. teammates)

- **Onboarding**: a first-run explainer of the three modes + the privacy model (the
  `demo/explainer.py` copy is a start).
- **Empty states, error copy, mobile layout** review for non-technical users.
- **Usage visibility**: show users their own quota/remaining (ties to §2).
- **Support surface**: a way to report bugs / abuse.
- **Feature flags** to dark-launch and to disable search globally if Brave spend spikes.

---

## 9. Suggested sequencing

**Phase A — Decisions & safety (blockers, days):**
1. Router decision §1 (honest-demo banner *or* self-deployed router).
2. Rotate the SSH key + audit secrets §7; add secret scanning.
3. Global spend circuit-breaker + per-user search cap §2 (even crude, before any public URL).

**Phase B — Public-safe single-box beta (1–2 weeks):**
4. TLS + domain + secure cookies + locked ports §5.
5. Real transactional email for verify/reset (with the §2 egress decision) §4.
6. Automated encrypted backups + key custody + restore test §5.
7. ToS + Privacy Policy + account data export §6.
8. CI running tests incl. egress keystone §5.
9. CAPTCHA/verification-gating on signup §2.

**Phase C — Scale-out (only if beta validates, weeks):**
10. Redis for consent coordination + distributed rate limits §3.
11. Shared storage (S3/DB) for conversations + files; then multi-worker/multi-box §3.
12. Full observability + alerting + on-call §5.

---

## 10. What's already good (don't rebuild)

- The **egress allowlist keystone** (`egress.py`) + its autouse test — the privacy spine.
- Per-user **structural isolation** + **encryption at rest** (Fernet) for conversations,
  projects, files; account deletion purges it.
- The **no-auto-mint** key discipline in prod (`_env_key(required=True)`) — prevents the
  silent data-loss footgun.
- Request **body-size middleware**, upload caps, task caps, per-user + per-IP rate limits,
  CSRF origin check, opaque error refs (no content leaks), `SameSite=lax` + revocation
  generation on sessions.
- The **prod compose** already documents the proxy/forwarded-IP/single-worker pitfalls.
- 220 backend tests + a web test suite.

The foundations are strong; the work to go public is mostly **decisions, cost control,
state externalization, and the operational/legal wrapper** — not a rewrite of the agent.
