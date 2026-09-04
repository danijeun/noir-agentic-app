# Edit-and-resend — deep audit + plan

> **STATUS: IMPLEMENTED 2026-09-01.** §1.1-§1.4 landed (`web/src/lib/resend.ts`,
> `runtime.tsx`), §2 landed as `web/tests/resend.test.mjs` (6 cases, 43 web
> tests green; 405 backend tests green). The backend turn-semantics case §2
> asked for already existed as `test_truncate_rewinds_to_keep_turns`. Deployed
> to the AWS box (bundle `index-B1PAEoGf.js`).

Goal: pressing **Edit** on a user turn, changing nothing, and pressing **Update**
re-sends that exact prompt in place — the turn is replaced, not duplicated, and
nothing else about the thread changes. Edits that DO change the text must behave
the same way, with the new text.

## 0. Audit (2026-09-01)

### 0.1 The path

```
ActionBarPrimitive.Edit            thread.tsx:650   → composer.beginEdit()
EditComposer / ComposerPrimitive   thread.tsx:659   → "Update" = ComposerPrimitive.Send
assistant-ui handleSendEdit        ExternalThread.js:26
runtime.onEdit                     runtime.tsx:582
runtime.resendFrom                 runtime.tsx:550
POST /api/conversations/{id}/truncate  server.py:691  → store.truncate (store.py:222)
runtime.runTask                    runtime.tsx:274  → POST /api/chat
```

### 0.2 What "no changes" does today — RULED IN and RULED OUT

Three plausible causes were checked against the installed
`@assistant-ui/react@0.14.18` source, not assumed:

- **"The composer opens empty, so an unchanged Update sends nothing."** RULED
  OUT. `useComposerClientResource` seeds the composer from the message on the
  `isEditing` transition (`ExternalThread.js:140-148`), so the original text is
  present.
- **"Send is disabled when the text is unchanged."** RULED OUT.
  `canSend: isEditing && !isEmpty && !isSendDisabled` (`ExternalThread.js:171`)
  — there is no equality check against the original. An unchanged Update *does*
  fire `onEdit`.
- **The index math is off by one.** CONFIRMED — this is the defect.

### 0.3 The defect (D1): `parentId` does not mean the parent

`handleSendEdit` stamps the outgoing message with the id of the message **being
edited**, not of its parent (`ExternalThread.js:26-32`):

```js
onEdit?.({ ...msg, parentId: message.id, sourceId: message.id });
```

`runtime.tsx:582` reads it as a true parent and adds one:

```ts
const parentIdx = msgs.findIndex((m) => m.id === message.parentId);
const editIndex = parentIdx + 1;      // ← off by one
await resendFrom(editIndex, textOf(message.content));
```

`resendFrom(userIndex)` keeps `userIndex` turns (`slice(0, userIndex)` +
`truncate(keep=userIndex)`), so `+1` **keeps the turn being edited** and appends
the edited text as a new one. Reproduced by replaying the contract:

```
CURRENT                                   FIXED
  user: what is NOIR?                       user: what is NOIR?
  assistant: NOIR is ...                    assistant: NOIR is ...
  user: how does the router work?           user: how does the router work? (resent)
  user: how does the router work? (resent)
```

With no changes made, the thread ends up with **the same prompt twice in a row**,
client-side and in the encrypted store. The agent then answers a history in which
the user asked the identical question twice, which is why the reply to an
"unchanged" edit is not the reply you had.

The neighbouring `onReload` is **correct** and must not be "fixed" to match:
`useExternalThread.handleReload` (`ExternalThread.js:272-278`) computes
`parentId = messages[messageIndex - 1].id` before calling `onReload`, so there
the `+1` is right. The two callbacks genuinely use different conventions.

### 0.4 Secondary defects found in the same path

- **D2 — attachments are dropped.** `runTask` binds files from
  `pendingFilesRef` (the composer upload queue), which is empty on a resend, so
  editing a turn that carried file chips silently re-sends it **without its
  files** (`runtime.tsx:276-279`). Affects regenerate identically. The edit
  composer even keeps showing the attachments (`updateFromMessage` restores
  them), so the UI promises what the resend does not deliver.
- **D3 — a lookup miss wipes the thread.** If `findIndex` returns `-1`
  (id not in the current array — a thread switch mid-edit, a reload that
  re-keyed messages), `editIndex` becomes `0`, and `resendFrom(0)` truncates the
  conversation to zero turns. A failed lookup should abort, never rewind to the
  start. Same hazard in `onReload`'s `if (idx < 0) return` guard, which D3 shows
  `onEdit` is missing.
- **D4 — no test coverage.** `web/tests/*.test.mjs` (node --test) covers
  markdown, remark-br, api-errors and singleflight. Nothing pins the rewind
  index, so D1 was invisible to CI.
- **D5 — the rewind is not atomic.** `truncateConversation` is awaited, then
  `runTask` POSTs. A failure in between leaves the store rewound with no new
  turn; the client state and the server state can diverge silently.

## 1. The fix

### 1.1 Extract the index math (enables D4)

New `web/src/lib/resend.ts`:

```ts
/** Number of turns to KEEP when re-sending the message identified by `id`.
 *  assistant-ui's edit callback reports the edited message's OWN id in
 *  `parentId`; its reload callback reports the PRECEDING message's id. The two
 *  conventions differ by exactly one, so each caller states its own. */
export function keepCountForEdit(msgs: {id: string}[], editedId: string | null): number | null
export function keepCountForReload(msgs: {id: string}[], parentId: string | null): number | null
```

Both return `null` when the id is absent (D3) — the caller aborts. Pure
functions, no React, directly unit-testable.

### 1.2 Correct `onEdit`

```ts
const onEdit = useCallback(async (message: AppendMessage) => {
  const keep = keepCountForEdit(messagesRef.current, message.parentId ?? null);
  if (keep === null) return;                       // D3: never rewind on a miss
  await resendFrom(keep, textOf(message.content), { files: filesAt(keep) });
}, [resendFrom]);
```

### 1.3 Carry the original attachments (D2)

`runTask(task, opts?: { files?: StoredFileMeta[] })` — when `opts.files` is
given, bind those to the new user turn and send their ids, instead of draining
`pendingFilesRef`. `resendFrom` reads them off the turn being replaced. The
files themselves already live in the host-local encrypted store and are
referenced by id, so nothing is re-uploaded and no new egress appears.

### 1.4 Make the rewind atomic enough (D5)

Wrap the truncate + send: if `truncateConversation` rejects, surface the error
in the message list and leave the thread untouched. Do not `setMessages` before
the truncate resolves.

## 2. Tests

**`web/tests/resend.test.mjs`** (node --test, matching the existing suite):

1. edit with **no changes** → keep count is the edited turn's index; the replay
   yields exactly one copy of the prompt (the D1 regression test).
2. edit with changed text → same index, new text.
3. edit the **first** user turn (`parentId` = `u1`, index 0) → keep 0.
4. unknown id → `null`, and the caller performs no truncate.
5. reload → keep count equals the index of the parent user turn (pins the
   *different* convention so a future refactor cannot collapse the two).

**Backend**: `tests/test_conversations.py` already covers `truncate`; add one
case asserting `keep` is measured in turns (user and assistant each count as
one), since the whole index contract rests on it.

**Manual**: edit-with-no-change on a turn that has file chips → same prompt,
same chips, one user bubble; reload the page and confirm the store agrees.

## 3. Order and risk

1. §1.1 + §1.2 + tests 1-5 — the actual bug, ~1h, low risk, pure index math.
2. §1.3 attachments — ~1h, touches `runTask`'s signature (three callers).
3. §1.4 atomicity — ~30m.

Privacy: unchanged. No new egress, no new persistence, no new logging; file ids
are already host-local and the resent prompt goes through the same `/api/chat`
path as any other turn (CLAUDE.md §2).

## 4. Rejected alternatives

- **Skip the round trip when the text is unchanged and just re-run the answer.**
  Rejected: the user pressed Update expecting a fresh answer, and a no-op that
  silently keeps the old reply is indistinguishable from a broken button.
- **Make `onEdit` and `onReload` share one index helper.** Rejected: their
  `parentId` conventions genuinely differ (§0.3); one shared helper would have
  to re-encode that difference at the call site anyway, and hiding it invites
  exactly this bug again.
