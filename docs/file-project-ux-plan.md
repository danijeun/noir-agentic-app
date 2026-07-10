# File & Project Hierarchy UX — ChatGPT-style Redesign Plan

> Goal: make it obvious **where files live** (this chat vs this project) and **where to
> upload them** (the chat itself, not a settings dialog). Mirror ChatGPT's mental model:
> *Projects* (shared files + instructions + their chats) and *Chats* (per-conversation
> files via the composer), with files surfaced as content, never as settings.
>
> Hard constraint: **no change to the privacy boundary or egress allowlist.** This is
> purely a frontend re-layout over the *existing* file APIs (`/api/projects/{id}/files`,
> `/api/conversations/{id}/files`). No new endpoints required for P1–P2; one optional
> convenience endpoint in P3.

## 1. Problem (current state)

Three file scopes, each behind a different sidebar-header icon:
- Conversation files → `DocumentManager` dialog (`FileText` icon)
- Project files → `ProjectPanel` dialog (`Settings` gear — the "upload in settings" the user dislikes)
- Composer `+` → uploads to current conversation but only shows a transient chip

Result: files feel like configuration; no on-screen sense of *where a file is saved*;
projects have no page, only a gear-dialog.

## 2. Target model (ChatGPT parity, adapted)

```
Sidebar                      Main pane
─────────                    ─────────
[ + New chat ]               ┌─ when a CHAT is open ──────────────┐
                             │  Thread (messages)                  │
Projects                     │  Composer with 📎 + drag-and-drop   │
  ▸ Research                 │  "Files in this chat" affordance    │
  ▸ Cover letters            └─────────────────────────────────────┘
                             ┌─ when a PROJECT is selected ───────┐
Chats                        │  PROJECT OVERVIEW (new view)        │
  • How does NOIR…           │   • Name + instructions (inline)    │
  • Draft email…             │   • Project files (drop zone)       │
                             │   • Chats in this project (list)    │
                             │   • [ + New chat in project ]       │
                             └─────────────────────────────────────┘
```

Key principles:
1. **Files are content, not settings.** Remove file management from header gear/dialogs;
   give each scope a *visible* file area.
2. **Two clear scopes, always labeled:** "Files in this chat" and "Project files",
   shown where the user is working — never hidden behind an icon.
3. **Upload where you'd expect:** composer `📎` + **drag-and-drop onto the chat**;
   project files via a drop zone on the project page.
4. **Plain wording:** "Chats" (not "Home / unfiled chats"), "Projects".

## 3. Phases

### P1 — Per-chat files become visible & obvious (frontend only)
- **Drag-and-drop onto the thread**: drop files anywhere on the message pane → routes
  through the existing composer attachment adapter (`attachments.ts`) →
  `/api/conversations/{id}/files`. Show a drop overlay ("Drop to add to this chat").
- **Persistent "Files in this chat" bar**: a small, always-visible strip at the top of the
  thread (or above the composer) showing attached files as chips with a count, e.g.
  `📎 3 files in this chat`. Click → expands the existing `FileManager` inline (reuse
  `FileManager` with `base=/api/conversations/{id}`), not a separate dialog buried in the header.
- **Keep `MessageFileChips`** for files attached to a specific past turn (already works).
- Remove the `FileText` `DocumentManager` icon from the sidebar header (folded into the
  thread file bar). Keep `DocumentManager` component but render it inline, not as a header dialog.
- Files: `web/src/components/assistant-ui/thread.tsx`, new `ChatFilesBar.tsx`,
  `web/src/App.tsx` (drop wiring), reuse `FileManager.tsx`.

### P2 — Project becomes a first-class page (frontend only)
- New `ProjectOverview.tsx` view rendered in `<main>` **instead of the Thread** when a
  project is selected *and* no chat is open (ChatGPT behavior: selecting a project lands
  on its overview, "New chat" opens the thread).
- Project overview shows, all inline (no dialog):
  - Editable **name** + **instructions** (move logic out of `ProjectPanel`).
  - **Project files** drop zone (reuse `FileManager` with `base=/api/projects/{id}`).
  - **Chats in this project** list + `+ New chat in project`.
  - Delete project (kept, less prominent).
- Retire the `Settings` gear dialog (`ProjectPanel`) — its three jobs (instructions,
  files, delete) move onto the overview page. Keep the component only if a compact "edit"
  affordance is still wanted.
- App state change: `App.tsx` needs a notion of "project selected but no active chat" →
  render `ProjectOverview`; selecting/creating a chat renders `Thread`.
- Sidebar copy: rename "Home (unfiled chats)" → "Chats" section header; projects listed
  above as today (`ProjectsSidebar.tsx` minor edits).
- Files: new `ProjectOverview.tsx`, `App.tsx` (view routing), `ProjectsSidebar.tsx`,
  reuse `FileManager.tsx`, delete/trim `ProjectPanel.tsx`.

### P3 — Polish & affordances (optional)
- "Move chat to project" / "Remove from project" action on a chat (needs a small
  `PATCH /api/conversations/{id}` project-id endpoint if not present — verify in
  `api/server.py` / `conversations/store.py`).
- Empty-state coaching on the project overview and the chat file bar.
- Tooltip/explainer: "Project files are shared across every chat in this project; chat
  files apply only here" — reinforces the hierarchy. Keep the host-local/encrypted note.

## 4. What does NOT change
- All file APIs, encryption, chunking, retrieval, and the egress allowlist are untouched.
- No new model calls, no new egress host; `tests/test_egress.py` stays green.
- `attachments.ts` adapter (composer → conversation ingest) is reused as-is; drag-and-drop
  feeds the same path.

## Status — P1 + P2 SHIPPED (2026-06-30)

Implemented (frontend only, zero backend / egress change; web typecheck + `vite build` green):
- **`ChatFilesBar.tsx`** — always-visible "Files in this chat" strip at the top of an open
  chat; expands the inline `FileManager` (conversation scope). Composer `+` and drag-and-drop
  (the composer already had `AttachmentDropzone`) feed the same store and show up here.
- **`ProjectOverview.tsx`** — first-class project page in the main pane (name, editable
  instructions, project-files drop zone, "Chats in this project" list, New chat, delete).
- **`App.tsx`** — `mainView` state ("chat" | "project"); selecting a project shows the
  overview, opening/starting a chat shows the thread. Removed the header gear + "Conversation
  files" dialog icons; kept `BackupControls`.
- **`runtime.tsx`** — `onNewThread` callback so the thread-list "+" leaves the project page.
- **`ProjectsSidebar.tsx`** — "Home (unfiled chats)" → "Chats".
- Deleted superseded `ProjectPanel.tsx` (gear dialog) and `DocumentManager.tsx` (header dialog).

Not yet done: P3 (move-chat-between-projects UI — backend `patchConversation` already supports
`move_project`; only the affordance is missing).

## 5. Sequencing & risk
- P1 first — highest impact, lowest risk, pure frontend reuse of `FileManager`.
- P2 is the bigger lift (a new main-pane view + `App.tsx` view routing) but no backend work.
- P3 only if a chat needs to move between projects (verify backend support first).
- No backend tests affected by P1–P2; web typecheck + build is the gate. Verify live:
  drag-drop ingest, project file upload from the overview, chat scoping unchanged.
</content>
