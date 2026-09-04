# NOIR-RAG for a University — Deep Implementation Plan

> Private RAG over student data (SIS / LMS / advising notes / docs) where the **corpus and
> all retrieval stay on campus**, and the **cloud LLM never sees plaintext**. Built on the
> NOIR / OppyAI "Neural Crypto" router (encoder `θe` + decoder `θd` on campus, blind core
> `θm` in cloud). Aligns with `noir/CLAUDE.md` §2 (Prime Directive) and reuses the existing
> agentic-demo components.

---

## 0. The core insight (why NOIR fits RAG perfectly)

A normal cloud RAG stack leaks twice: (1) you send **documents to a cloud embedding API** at
ingest, and (2) you send **retrieved student records as prompt context** to a cloud LLM at
query time. Both expose PII.

NOIR removes leak #2 structurally: generation runs cloud-side, but the router encodes the
prompt+context into **IND-protected embeddings** before anything leaves campus, and the core
generates while blind. We remove leak #1 by doing **all retrieval-side embedding locally**
(retrieval never needs the cloud at all).

**Net guarantee:** the only thing that ever leaves the campus trust zone is (a) IND
embeddings to the NOIR core over mTLS, and (b) nothing else. Student PII in plaintext never
crosses the boundary.

This is *not* the same as NOIR's own encoder — retrieval embeddings are a separate, local
model. Don't conflate them.

---

## 1. Trust zones

```
┌─────────────────────────────── CAMPUS TRUST ZONE (university-controlled) ───────────────────────────────┐
│                                                                                                          │
│  SIS (Banner/PeopleSoft/    Ingestion &      Local embedding     Vector store +      Agentic RAG layer   │
│  Workday) · LMS (Canvas) ·  de-ID pipeline → model (GPU,     →   ACL metadata    →   (ReAct loop,        │
│  advising notes · PDFs      (PII tagging,        on-prem)          (pgvector/           retrieval, gates, │
│                              chunking)                             Qdrant, encrypted)   quarantine)       │
│                                                                                              │           │
│                                                        NOIR ROUTER container (θe/θd) ◄────────┘           │
│                                                        self-deployed on campus GPU                        │
│                                                                  │ IND embeddings only, mTLS              │
└──────────────────────────────────────────────────────────────────┼──────────────────────────────────────┘
                                                                     ▼
                                                   ┌──────────── CLOUD (BLIND) ────────────┐
                                                   │  NOIR core θm — sees only IND          │
                                                   │  embeddings, never plaintext           │
                                                   └────────────────────────────────────────┘
   EXTERNAL: none for student-data queries. (Optional gated web search exists in the demo but
   must NEVER receive PII — hard-blocked for this corpus.)
```

**Decision: self-deploy the router on campus.** Per `CLAUDE.md` §2.6, the hosted
`api.oppyai.com` router would see plaintext. For a FERPA-faithful deployment that is
disqualifying — the router **must** run in the campus trust zone (on-prem GPU host:
16+ vCPU, 64GB+ RAM, NVIDIA GPU, CUDA 12.8+, port 8008, mTLS to the core). Hosted router is
acceptable only for a non-PII demo with synthetic data, clearly labeled.

---

## 2. Query data flow (the critical path)

1. **AuthN** — user (advisor / registrar / faculty / student) signs in via campus SSO
   (SAML/OIDC against Shibboleth/Azure AD). No anonymous access.
2. **AuthZ context** — resolve the user's **entitlements**: role, department, advisees,
   courses taught, sensitivity clearances. This becomes a retrieval filter, computed
   **before** retrieval (need-to-know is enforced at retrieval, not at generation).
3. **Query embedding** — local embedding model embeds the question. Stays on host.
4. **Filtered vector search** — top-k over the local vector store, with a **hard ABAC
   pre-filter** so the user can only match chunks they're entitled to (FERPA). Hybrid:
   dense + BM25/keyword + metadata filter.
5. **Context assembly** — retrieved chunks (plaintext, on trusted host) + question →
   prompt. Optional defense-in-depth: direct identifiers already pseudonymized at ingest
   (§3), re-hydrated only in the final answer locally.
6. **Generation via NOIR router** — `ModelClient` → router encodes to IND embeddings →
   core generates blind → router decodes → answer text returns to campus.
7. **Post-processing** — re-hydrate placeholders, output ACL check (belt-and-suspenders:
   answer cites only entitled chunks), redact anything unexpected.
8. **Audit** — log who/what/when/which record-ids retrieved (FERPA §99.32 disclosure
   record), **content not logged** (`CLAUDE.md` §2.4). Counts/timings only in telemetry.

The cloud touched the data at exactly one step (#6), and only as IND embeddings.

---

## 3. Ingestion pipeline (all local)

| Stage | What | Tech |
|---|---|---|
| **Connectors** | Pull from SIS, LMS, advising/CRM, shared drives, email | Banner/Ethos API, Canvas LMS API, Workday RaaS, file crawlers; batch + incremental CDC |
| **Normalize** | To canonical docs with provenance (source system, record id, owning unit) | Python ETL |
| **PII classify** | Tag direct identifiers (name, SSN, ID, DOB), quasi-identifiers, FERPA "directory vs non-directory", sensitivity level | Presidio / regex + ML NER, local |
| **De-identify** | Replace direct identifiers with stable placeholders (`<STUDENT_7F3A>`); map kept in a **local sealed vault** (KMS/HSM-backed). Defense-in-depth even though NOIR already blinds the cloud | Local tokenization vault |
| **Chunk** | Semantic chunking, preserve record boundaries; never mix two students in one chunk | Recursive/structural splitter |
| **Embed** | **Local** embedding model on campus GPU (e.g. bge-large / e5-mistral / instructor). **Never a cloud embedding API.** | sentence-transformers, on-prem |
| **Index** | Upsert vectors + ACL metadata into encrypted vector store | pgvector / Qdrant / Milvus |

**ACL metadata per chunk** (the load-bearing part for FERPA):
`{record_owner, department, program, course_id, sensitivity_level, directory_flag,
allowed_roles, allowed_principals}`. Retrieval filters on these.

Encryption at rest for the vector store, the metadata DB, and the tokenization vault
(`CLAUDE.md` §2.3: encrypt memory at rest, never sync, strip identifiers to placeholders).

---

## 4. Access control & FERPA (non-negotiable)

- **ABAC pre-filter at retrieval.** The query to the vector store always carries the user's
  entitlement predicate. A faculty member can only retrieve chunks for their own advisees /
  courses; registrar roles broader; a student only their own record. No post-hoc filtering —
  if you retrieve it, you were entitled to it.
- **Row/record-level isolation.** One student's data is never co-embedded with another's.
- **Disclosure audit log.** Immutable, append-only, on campus: who accessed which record id,
  when, for what query purpose. Satisfies FERPA disclosure-tracking.
- **Purpose binding.** Optional: require the user to state purpose; log it.
- **No training, no cloud learning** (`CLAUDE.md` §9). Student data is never used to fine-tune
  anything, on either side. Core is inference-only and blind.
- **Right to deletion / correction.** Ingestion is keyed by source record id so a delete in
  the SIS propagates to chunk deletion + vault entry removal.

---

## 5. Privacy boundary & egress (the keystone)

Reuse the demo's **egress allowlist test** (`CLAUDE.md` §7) as the merge-blocking guard.
For the university build the allowlist is **just `{router}`** (mTLS to the campus router,
which alone talks to the core). Specifically:

- **No web search** on student-data queries. If a separate general-knowledge mode exists, it
  is hard-isolated and a sensitivity gate blocks any PII from reaching Brave. Default for the
  RAG corpus: search disabled.
- **No cloud embedding, no analytics, no external logging.** Telemetry = counts + timings.
- **mTLS** router↔core; pin the core address (`NEURAL_ROUTER_CORE_ADDRESS`).
- The egress test fails the build on any outbound destination outside the allowlist.

---

## 6. Threat model

| Threat | Mitigation |
|---|---|
| Cloud core compromised / subpoenaed | Sees only IND embeddings — NOIR's blindness guarantee. No plaintext to seize. |
| Network MITM router↔core | mTLS, pinned cert. |
| Embedding inversion / reconstruction from IND embeddings | NOIR IND property + per-tenant isolation; treat as the protocol's job, don't weaken it. Keep router self-deployed. |
| University insider | ABAC + immutable audit + encryption at rest + least privilege; vault keys in HSM. |
| Prompt injection via ingested docs (e.g. malicious advising note) | **Dual-LLM quarantine** (CaMeL, `CLAUDE.md` §5): retrieved content may be summarized but can never trigger an action/tool. |
| Cross-student leakage in answers | Record-level chunking + ABAC pre-filter + output ACL re-check. |
| PII leak via the one egress | Egress allowlist test; search disabled for this corpus. |
| Re-identification via quasi-identifiers in the prompt | Pseudonymization at ingest; cloud only ever sees IND embeddings anyway. |

---

## 7. Reuse from the existing agentic demo

- `model_client/` — `ModelClient` over the router (point at the **self-deployed** base URL).
- Egress test — extend with the `{router}`-only allowlist.
- `quarantine/` — wrap all retrieved chunks before they influence any tool decision.
- `memory/` — redaction / tokenize / Jaccard utils for the local retrieval + de-ID path.
- `loop/` + `mode_router/` — RAG becomes a tool/step in the ReAct loop (`retrieve` action →
  observe chunks → generate). "auto" mode self-decides retrieve-vs-answer (see
  `[[noir-chat-mode-no-tools]]` memory).

New components to add: `ingest/`, `embed_local/`, `vectorstore/`, `acl/`, `audit/`.

---

## 8. Phased build plan

- **P0 — Boundary first.** Self-deploy router on campus GPU; `ModelClient` against it;
  egress test green with `{router}`-only allowlist; synthetic student data only.
- **P1 — Local retrieval.** Local embedding service + vector store + chunking; ingest a
  synthetic SIS export; hybrid search working, no ACL yet.
- **P2 — ACL + FERPA.** ABAC pre-filter, entitlement resolution from SSO claims, immutable
  audit log, record-level isolation tests.
- **P3 — De-ID + vault.** PII classification, pseudonymization, sealed local vault,
  re-hydration on output.
- **P4 — RAG-in-loop + quarantine.** Wire retrieval as a loop step; quarantine all retrieved
  content; output ACL re-check + redaction.
- **P5 — Real connectors.** Banner/Canvas/Workday connectors, incremental CDC, deletion
  propagation. Pilot with one department, real (consented) data.
- **P6 — Eval + hardening.** Retrieval quality (recall@k, faithfulness), FERPA red-team
  (can user X retrieve student Y?), injection red-team, load/latency, egress audit.

---

## 9. Evaluation

- **Retrieval:** recall@k, MRR on a labeled question→record set; faithfulness/groundedness of
  answers (LLM-as-judge **offline only**, per `CLAUDE.md` §5 — never on the live path).
- **Privacy/compliance:** automated ABAC tests (every role × every record class), egress test
  green, audit-completeness test (every disclosure logged), no-plaintext-egress assertion.
- **Robustness:** prompt-injection corpus (poisoned advising notes), cross-student leakage
  probes.

---

## 10. Open questions to confirm

1. **Router self-deploy is mandatory here** — confirm OppyAI provides the customer-side
   container + Docker creds + a campus GPU host is available. Without it, hosted router sees
   plaintext → not FERPA-faithful.
2. Which systems of record are in scope first (SIS only? + LMS? + advising notes?).
3. Embedding model choice + GPU budget (retrieval embedding is separate from NOIR's encoder).
4. Vector store choice (pgvector if you want it inside the existing Postgres/FERPA-audited DB;
   Qdrant/Milvus for scale).
5. Identity source for entitlements (Shibboleth attributes? Azure AD groups? Banner roles?).
6. Data residency / on-prem vs university-controlled cloud VPC for the trust zone.
