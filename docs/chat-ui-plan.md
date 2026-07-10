# NOIR Chat-UI Buildout — Deep Plan

> Decisions baked in: add email/password **alongside** Google; **no user-facing model
> controls** — neither a mode picker nor temperature/max-token sliders. Mode AND sampling
> stay server-side (the agentic layer owns them; exposing them fights its routing and adds
> no value). Email verification via **host-local token (egress option A)** unless changed.
> Keeps the egress allowlist keystone intact.

## 1. Current state (checklist audit)

| Area | State |
|---|---|
| Auth | Google OAuth (Auth Code + PKCE) only; host-local Fernet session cookie; per-user `sub` partition. Missing: email/password, signup, verify, forgot-password, profile/settings, session-expiry UX. |
| Chat experience | Multi-conversation, streaming (NDJSON), multi-turn history, markdown + shiki code, error/loading states. Missing: copy, stop, regenerate, edit & resend. |
| Modes & params | Auto-classified server-side (chat/thinking/search/converse); thinking rendered separately. Missing: user mode picker, temperature/max-token controls. |
| Local data | Conversations server-side **encrypted**, per-user isolated. Missing: chat search, import/export. (Host-local, not browser IndexedDB — deliberate stronger guarantee.) |
| Files & context | Attach → server parse → chunk → Jaccard retrieval → prompt. Missing: document manager UI, delete. |
| Layout & nav | Sidebar + thread. Missing: landing page, settings modal, mobile drawer, conversation search. |
| Backend deps | Streaming chat, OpenAI-compatible router proxy, gated Brave search, config bootstrap. Missing: password-auth APIs, mode/param passthrough, stop/cancel + regenerate handling. |

## 2. Hard constraints (CLAUDE.md)

- **Egress allowlist is the keystone** (`{router, brave, google-jwks, google-token}`); `tests/test_egress.py` fails the build on any new host.
  - ⚠️ Email verification / forgot-password normally need SMTP egress (new host). Resolution:
    **(A)** no email sending — verification + reset use a host-local token shown in UI / written locally (recommended, zero new egress); **(B)** add an SMTP/email-API host to the allowlist as a documented 4th egress. Plan assumes (A).
- No password/secret in code/logs/repo; password hashes go in a new **encrypted host-local** user store (Argon2id).
- All model calls via the router; mode/param controls only tune the existing `CompletionRequest`.
- Never log prompt/content; new telemetry = counts/timings only.

## 3. Phases

### P1 — Chat UX polish (frontend-heavy, low risk)
- Copy button (`ActionBarPrimitive.Copy`).
- Stop generation: wire existing `AbortController` (`runtime.tsx`) to assistant-ui `onCancel`.
- Regenerate (`onReload`): re-POST last user turn with same `conversation_id`; add `regenerate` flag to `ChatRequest` so the user turn isn't double-stored and the prior assistant turn is popped.
- Edit & resend (`EditComposer`): truncate conversation at the edited turn server-side, then resend.
- Files: `web/src/components/assistant-ui/thread.tsx`, `web/src/runtime.tsx`, `web/src/api.ts`, `api/server.py` (truncate + regenerate flag), `conversations/store.py` (`truncate`).

### P2 — DROPPED (no user-facing model controls)
- ❌ **Mode picker dropped (2026-06-20):** a Chat/Thinking/Search/Auto toggle fights
  the agentic layer's own routing — mode stays server-classified.
- ❌ **Temperature/max-token sliders also dropped (2026-06-20):** sampling stays
  server-side per-mode preset; exposing it adds no value to the agentic demo.
- Everything was fully reverted: `ModePicker.tsx`, `SettingsDialog.tsx`, `settings.ts`,
  the `RunOverrides` class + `mode_override`/`overrides` plumbing across
  `api/server.py`, `runner.py`, `loop/controller.py`. Back to the 79-test baseline.
- Mode that ran is still shown in the run-meta chip (`_meta_line`) — informational only.

### P3 — Email/password auth (alongside Google) — egress option (A) — DONE
- ✅ Egress option **A confirmed** (2026-06-20): no SMTP, no new egress host.
- ✅ `auth/local.py`: `LocalUserStore` — one Fernet-encrypted host-local file
  (`auth_store/users.json.enc`), **stdlib scrypt** password hashing (no new dep,
  not Argon2), `sub = pw:<uuid>`, per-user salt, timing-uniform auth, token
  account-enumeration guards. `NOIR_AUTH_USERS_KEY` (auto-mint disabled when enabled).
- ✅ APIs (`api/server.py`): signup (auto-login) / login / verify / forgot / reset
  (verify+reset tokens returned in body, shown in UI, never emailed) / change-password
  / delete-account; all mint the **same** `SessionCodec` cookie, so downstream
  `UserSpace` is unchanged. `AuthContext` extended; password store optional (None ⇒ 503).
  `Runner.purge_user(sub)` rmtree's the conversation dir on account deletion.
  `/api/config` exposes `password_auth`.
- ✅ Frontend: `components/auth/AuthScreen.tsx` (sign in / sign up / forgot+reset,
  host-local token panels) with Google as an alternate button;
  `components/auth/AccountDialog.tsx` (change password, delete account, verify status)
  in the sidebar; `api.ts` `setUnauthorizedHandler` → 401 mid-session drops to sign-in.
- Verified e2e (TestClient): signup→verify→logout→login, forgot/reset, wrong-pw 401,
  change-password, delete-account purges the conv dir + invalidates the session.
  90 backend tests pass (+11 `test_local_auth.py`); web typechecks + builds.

### P4 — Layout, nav, document manager, search — DONE
- ✅ Document manager: `GET /api/documents` + `DELETE /api/documents/{name}`
  (`DocumentStore.remove` evicts doc + its chunks); UI `components/DocumentManager.tsx`
  dialog (list/remove, chunk counts) in the sidebar header, refreshes on upload.
- ✅ Conversation search: client-side title filter — search box in the sidebar wired
  through `useNoirRuntime(onActivity, filter)` which filters the thread-list adapter.
- ✅ Responsive sidebar: static on desktop (`md:static`), slide-in drawer + backdrop on
  mobile with a hamburger top bar in `<main>`.
- ✅ Privacy explainer: `components/PrivacyDialog.tsx` (renders `config.zones` + banner);
  the sidebar posture banner is now the trigger. Serves as the educational "landing"
  surface; `AuthScreen` is the pre-auth landing.
- Note: a unified "settings modal" was unnecessary — model controls were dropped (P2),
  and account / documents / privacy each have their own focused dialog.
- 91 backend tests pass (+1 doc-remove); endpoints verified live; web typechecks + builds.

### P5 — Import/export, hardening, tests, docs — DONE
- ✅ Export: `GET /api/conversations/{id}/export` (decrypted JSON); Import:
  `POST /api/conversations/import` re-encrypts into the user's space as a new
  conversation (bounded `MAX_IMPORT_TURNS`). UI `components/BackupControls.tsx`
  (download active chat / upload a backup) in the sidebar header; browser does the
  file I/O — nothing leaves the host.
- ✅ Hardening (`api/guards.py`): CSRF `check_origin` (rejects foreign `Origin`) +
  per-IP `RateLimiter` (20/60s) on sensitive auth POSTs (signup/login/verify/forgot/
  reset/callback); origin-check on change-password + delete-account. Counts-only,
  no new egress — `test_egress.py` stays green.
- ✅ Tests: `test_guards.py` (+4), doc-remove, truncate, local-auth — **95 backend
  tests pass**. Verified live: export→import round-trip, 404s, 403 foreign origin,
  429 after the limit.
- ✅ Docs: README (chat features + data + hardening), `.env.example`, this plan.

## Status: P1, P3, P4, P5 shipped. P2 intentionally cancelled (no user model controls).

## 4. assistant-ui usage
Use built-ins: `ActionBarPrimitive` (copy/reload/edit), `ComposerPrimitive` (cancel/attachments), `BranchPickerPrimitive`, `EditComposer`. The external-store runtime already supports `onReload`/`onCancel`/`onEdit` adapters — wiring them is the main lift, no runtime rewrite.

## 5. Sequencing
P1 → P2 first (low risk, demoable). P3 gated on egress decision. P4/P5 additive.
