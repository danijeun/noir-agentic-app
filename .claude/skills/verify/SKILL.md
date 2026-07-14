---
name: verify
description: Build, launch, and drive the NOIR demo (FastAPI bridge + React SPA) to verify changes at the browser surface.
---

# Verifying the NOIR agentic demo

## Build the SPA
```bash
cd web && npm run build        # server serves web/dist; rebuild after frontend edits
```

## Launch the bridge (offline, no keys needed)
```bash
NOIR_BACKEND=stub NOIR_AUTH_ENABLED=0 \
  ~/.venvs/noir-demo/bin/uvicorn noir_agentic_demo.api.server:app \
  --host 127.0.0.1 --port 8899
```
- Always use the WSL venv `~/.venvs/noir-demo` (repo lives on NTFS; venv on ext4).
- Stub backend answers "stub response to: <msg>" — enough to exercise the full
  chat/upload/persistence pipeline without router or Brave keys.

## Drive the UI
- Playwright is installed in the same venv with Chromium ready:
  `~/.venvs/noir-demo/bin/python` + `sync_playwright`, headless works.
- Wait for `[data-slot='aui_thread-viewport']` before interacting.
- Composer input: `textarea[aria-label='Message input']`; Enter sends.
- Simulate drag-and-drop by building a `DataTransfer` in page context
  (`page.evaluate_handle` with `new File(...)` + `dt.items.add`) and
  `locator.dispatch_event("dragover"/"drop", {"dataTransfer": handle})`.
- Gotchas: composer attachment chips are icon-only (no filename text);
  the thread drop overlay exists in the DOM always (assert `is_visible()`,
  not `count()`); don't locate buttons by text that changes on hover/drag.

## Clean up
Delete test chats via the API so they don't pollute the encrypted store:
`GET /api/conversations` → `DELETE /api/conversations/<id>`. Then kill uvicorn.
