# Architecture

An orientation to the codebase. For the formal rationale behind each decision see
[technical-report.md](technical-report.md); for a narrative walkthrough of the running
system see [agentic-layer.md](agentic-layer.md).

---

## 1. The problem this system solves

Large language models are useful and remote. Sending a prompt to a hosted model means
handing the operator your plaintext — your documents, your questions, the shape of your
work. **NOIR** (NJIT, Phan et al., *USENIX Security 2026*) removes that trade-off by
splitting the model in two:

- an **encoder/decoder** (`θe`, `θd`) that runs on infrastructure *you* control, and
- a **core** (`θm`) that runs in the cloud and only ever sees IND-protected embeddings.

The cloud does the expensive computation while remaining structurally blind to the
content. OppyAI productizes this as the **Neural Crypto API**, exposed through a **router**
container that speaks an OpenAI-compatible interface on the trusted side and talks to the
blind core over mTLS.

That solves *inference* privacy. It does not, by itself, give you an **agent**.

Agents are where privacy usually dies. An agent searches the web, reads your files,
remembers across sessions, and calls tools — every one of those is a potential exfiltration
path, and none of them are covered by encrypting the model call. **This project is the
missing layer:** an autonomous agent built on top of the Neural Crypto API that adds
reasoning, tool use, retrieval, and memory *without opening a single new hole in the
privacy boundary underneath it.*

We do not reimplement NOIR's cryptography or the model split. Those live inside the
router and core. We are a disciplined client of the router's API.

---

## 2. Trust zones

Three zones, kept structurally separate. The zone boundary is the design's load-bearing
element — nearly every decision in this repo follows from which side of a line something
sits on.

```
┌─────────────────────────────────────────────────────────────┐
│ TRUST BUBBLE — your infrastructure                          │
│                                                             │
│   ┌───────────────────┐        ┌──────────────────────────┐ │
│   │  Agentic layer    │        │  Neural Crypto router    │ │
│   │  (this repo)      │───────▶│  θe encoder / θd decoder │ │
│   │                   │        │  INDVOCAB · LTOKENIZER   │ │
│   │  loop · gates     │◀───────│  OpenAI-compatible API   │ │
│   │  quarantine       │        └────────────┬─────────────┘ │
│   │  documents · auth │                     │               │
│   │  encrypted store  │                     │ mTLS          │
│   └─────────┬─────────┘                     │ IND embeddings│
└─────────────┼───────────────────────────────┼───────────────┘
              │                               ▼
              │ gated, minimized     ┌────────────────────────┐
              │ query only           │ BLIND CLOUD            │
              ▼                      │ core θm — OppyAI       │
   ┌──────────────────────┐          │ sees embeddings only   │
   │ EXTERNAL             │          └────────────────────────┘
   │ Brave Search (ZDR)   │
   └──────────────────────┘
```

**Trusted side.** The router *and* this agentic layer. All reasoning, all state, all
policy. Nothing here leaves the host except through a path described below.

**Blind cloud.** The core. Reached only by the router, only over mTLS, only as IND
embeddings. This repo cannot reach it and must not try.

**External.** Brave Search — the single deliberate egress, and only after passing the
gates in §4.

---

## 3. Request lifecycle

One user turn, end to end:

```
 browser (web/)
   │  POST /api/chat        same-origin, localhost
   ▼
 api/server.py              FastAPI bridge · streams NDJSON back
   │
   ▼
 runner.py                  assembles config, identity, document context
   │
   ▼
 mode_router/               classify: converse · auto · search
   │
   ▼
 loop/controller.py ◀───────────────────────────────┐  bounded by L steps
   │                                                │  and context budget
   │  build context ──▶ model_client ──▶ router ──▶ core ──▶ router
   │                                                │
   │  parse response                                │
   ├── answer?  ──▶ synthesize, stream to client    │
   └── tool call? ──▶ gates ──▶ Brave ──▶ quarantine┘
```

The loop is written out explicitly rather than delegated to an agent framework. That is a
deliberate constraint: a privacy argument you cannot audit is not a privacy argument, and
frameworks hide the raw request and response. Every prompt, every parse, and every gate
decision is visible in this repository.

---

## 4. The egress path

The one place content deliberately leaves the host, and therefore the most carefully
constructed part of the system.

1. **The model requests a search.** It never performs one. A tool call is a *request*,
   parsed into a validated `ToolCall`.
2. **Necessity gate** — is a search actually required, or is this answerable from stable
   knowledge? Refusing unnecessary egress is the cheapest privacy win available.
3. **Sensitivity gate** (`tools/gates.py`) — a hard scan blocks queries carrying personal
   or identifying material, independent of model judgment.
4. **Human consent** — the user sees and approves the outbound query before it is sent.
5. **Brave Search** under a zero-data-retention agreement.
6. **Quarantine** (`quarantine/`) — retrieved text re-enters under the dual-LLM
   discipline (CaMeL): it may be *summarized*, but it may never *trigger an action*. This
   is the prompt-injection boundary. A malicious page cannot instruct the agent.

Results re-enter as ordinary user content through the router. The core stays blind
throughout.

### The egress guard

`noir_agentic_demo/egress.py` installs a **socket-level allowlist**. Any outbound
connection to a host outside the allowlist raises `EgressViolation`:

| Host | Why it is permitted |
| --- | --- |
| router base URL | every model call, by definition |
| `api.search.brave.com` | the gated search tool |
| `www.googleapis.com` | Google's **public** OIDC signing keys — public keys in, nothing out |
| `oauth2.googleapis.com` | OAuth code exchange — carries an auth code, never conversation content |

The last two are present only when `NOIR_AUTH_ENABLED` is set.

The guard is installed at runtime *and* autouse across the entire test suite, so a new
network call anywhere in the codebase fails tests before it can ship. **This is the
project's keystone.** It converts the privacy claim from a promise into an assertion that
CI re-checks on every commit.

---

## 5. Package map

```
noir_agentic_demo/
├── egress.py          Socket allowlist. The keystone — start here.
├── runner.py          Composition root: wires config, identity, documents, loop.
│
├── model_client/      The single throat for all model traffic.
│   ├── client.py      OpenAI-compatible adapter over the router
│   ├── stub.py        Offline backend — full test suite with no network
│   ├── retry.py       Backoff + jitter on 429/5xx; never on 4xx
│   └── types.py       CompletionRequest / Response contracts
│
├── router_cfg/        Base URL, model id, auth header, sampling, thinking toggle
├── mode_router/       Classifies a turn: converse · auto · search
│
├── loop/              The ReAct controller
│   ├── controller.py  The step machine, bounded by L and the token budget
│   ├── prompts.py     Every system prompt, in one auditable place
│   ├── parser.py      Response → answer | tool call
│   └── context.py     Sliding-window context budget
│
├── tools/             Search: gates.py (necessity + sensitivity) → brave.py
├── quarantine/        Dual-LLM framing for untrusted retrieved text
├── documents/         On-host ingest: extract → chunk → BM25 rank → context
├── memory/            Shared text utilities (redaction, tokenize, Jaccard)
├── projects/          Projects and per-conversation file scoping
├── conversations/     Fernet-encrypted conversation store, partitioned per user
├── auth/              Google OIDC (PKCE) + host-local email/password identities
├── api/               FastAPI bridge; guards.py adds CSRF origin check + rate limit
├── eval/              Offline metrics and LLM-as-judge (eval-only, never on the live path)
└── demo/              Privacy-explainer copy

web/                   React 19 + assistant-ui SPA (Vite, Tailwind v4)
tests/                 21 suites; egress guard autouse throughout
eval/                  Benchmark harness, stage profiler, search evaluation
scripts/               Live diagnostics against the hosted router
```

### Invariants

Four rules the code is written to preserve. Each is enforced by tests, not just by
convention.

1. **All model traffic goes through `ModelClient`.** Nothing bypasses it. One adapter
   means one place to audit and one place to swap backends.
2. **No new egress.** The allowlist in `egress.py` is the complete set. Adding a host is a
   deliberate, reviewed act, not a side effect of adding a feature.
3. **Agent state stays local.** Memory, decisions, routing, and evaluation never sync.
   Conversations are Fernet-encrypted at rest and partitioned by user.
4. **Never log content.** Telemetry is counts and timings only — step counts, router-call
   counts, latencies, gate decisions. Never prompts, never documents, never answers.

---

## 6. Design decisions worth knowing

**An explicit loop, not a framework.** LangChain-style abstractions hide the request and
response. Here the loop is ~one file you can read, which is what makes the privacy
properties checkable.

**Prompted tool calls, with native calling held in reserve.** The router's native
function-calling regressed upstream (`tool_choice=auto` returns HTTP 502: the redeployed
decoder lacks a tool-call parser). The prompted-parse path needs no router-side tool
support, so it is the default; native remains behind `NOIR_NATIVE_TOOLS=1` for when the
decoder is redeployed. `scripts/diagnose_tool_502.py` re-checks this.

**A stub backend that is a first-class citizen.** The full test suite runs with no network
at all. This is a privacy feature as much as a convenience one: contributors never need a
key, and CI never needs an egress exemption.

**Context as a managed budget, not a hope.** The sliding window is explicit
(`LoopConfig.context_token_budget`), and token usage plus router-call counts surface in
the demo output rather than hiding in a log.

**What was deliberately removed.** An earlier reinforcement-learning layer (JitRL) was
built and then deleted. It required token logits and repeated tasks in a stable
environment; this stack exposes no logprobs and serves diverse one-off queries, so it was
structurally unable to work here. It is documented in the technical report as a negative
result rather than quietly left in place. The LLM-as-judge survives as an offline
evaluation metric only.

---

## 7. Extending the system

**Adding a tool.** Define it in `tools/`, route it through `GatePipeline`, and quarantine
anything it returns. If it reaches the network, you must add its host to `egress.py` —
and that diff is the review.

**Swapping the model.** `router_cfg/config.py` holds the model id (`NOIR_MODEL`). Models
differ in where they put the reasoning trace: some use a separate `message.reasoning`
field, others inline it in `content`. Check `model_client/client.py` before assuming.

**Running against a real privacy boundary.** The hosted `api.oppyai.com` router is
convenient but sees plaintext. For a privacy-faithful deployment, self-deploy the router
container on your own GPU host and point `NOIR_BASE_URL` at it — then plaintext never
leaves your infrastructure. See [DOCKER.md](../DOCKER.md).

---

## References

- **NOIR** — *USENIX Security 2026*, arXiv 2601.16354
- **CaMeL** — the dual-LLM quarantine pattern used in `quarantine/`
- **OppyAI Neural Crypto API** — platform.oppyai.com/doc
