# Safari: the search-consent dialog never appears (diagnosis + test + fix plan)

Status: written 2026-08-12 after the demo where the boss, on Safari, could not get the
web-search consent prompt and the turn appeared to hang forever.
**Tier 1 implemented 2026-08-13** (§4 marks each item). Tier 2/3 and the diagnostics in
§3 are still open — Tier 1 is mitigation and instrumentation-free hardening; it does not
by itself tell us WHICH hypothesis was true, so §3 Step 0/1 is still worth running.

---

## 0-REV2. THE SERVER LOGS SETTLED IT — 2026-08-13, deployed

Got SSH access (user is **`oppyai`**, not `ubuntu`) and ran the decisive check from §0-REV.

**No `POST /api/chat/consent` ever reached the server for the failing turns.** The last
consent request in the container's whole log is `2026-08-11T17:41:46` (a 200). The phone's
turns are `2026-08-12T21:14:25` and `2026-08-13T04:07:43`; the only later consent lines are
my own two probes at `04:28` (401/403). Every one of the 14 historical consent POSTs
returned **200 OK** — the endpoint has never once failed.

That eliminates the rest of the field:

- **Multi-instance / load balancing: RULED OUT.** `docker ps` shows exactly one app
  container, `Up 36 hours` — no second backend, and no restart during the test window.
  (The 409 instance guard stays as cheap insurance; it is not what bit us.)
- **401/403/404 on the decision: RULED OUT.** A rejected request would still be logged.
  Nothing was.
- **The dialog rendering, the stream delivery, the origin config: RULED OUT** (§0-REV).

So the tap on "Search & Continue" **never produced an HTTP request at all**. The remaining
explanation is client-side, before `fetch`: the click handler did not run. The best
candidate — and now the leading hypothesis — is the classic iOS one: Radix auto-focuses the
first focusable child when the dialog opens, which on iOS is the query **textarea**, which
raises the on-screen keyboard. The keyboard resizes the visual viewport, and WebKit
commonly consumes the next tap dismissing the keyboard instead of delivering it as a click.
The user sees a dialog that "accepted" nothing, and 180 s later an answer with no search.

**Fixed:** `onOpenAutoFocus` is now prevented on the consent dialog, so it opens with no
field focused and no keyboard — accepting as proposed is a single unobstructed tap.
Editing still works by tapping into the field.

**CONFIRMED 2026-08-13 by the user on the same iPhone: the consent flow works.** The
auto-focus → keyboard → swallowed-tap chain was the root cause; it was inferred from the
absence of a request in the log, and the fix verified it.

Lesson worth keeping: a "browser compatibility" bug produced five plausible client-side
hypotheses from research, and one line of server log killed all of them. Check whether the
request *exists* before theorising about why it failed.

### Deployed 2026-08-13 ~04:55 UTC

Commit `75ef018` pushed to `fix/answer-quality-gate-and-fusion`, shipped to the box and
verified live at `https://agent-chat.oppyai.com`:

| Check | Result |
|---|---|
| `GET /api/chat/pending` | **401** (route exists; was 404 on the old build) |
| `POST /api/chat/consent/ack` | **401** (route exists) |
| `POST /api/chat` with a foreign origin | **403** (new origin guard live) |
| `GET /` | 200, container `Up`, clean startup |

**Deploy procedure for this box** (there is no git checkout on it — deploys are file
copies): back up to `.deploy-bak-<ts>`, then `git archive HEAD | ssh … tar -x` into
`/home/oppyai/noir`, then
`docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build`.
`.env`, `auth_store/` and `conversations_store/` live only on the box — never overwrite
them. Rollback: restore from the `.deploy-bak-<ts>` named in `.last-deploy-bak`.

---

## 0-REV. REVISED DIAGNOSIS — 2026-08-13 (read this first; it supersedes §0–§2)

**The premise changed.** First-hand iPhone/Safari retest at `https://agent-chat.oppyai.com`:
the consent **dialog DID appear**. Accepting it is what fails — "the web search gets
cancelled" — and the answer landed at **~189 s**. The screen was watched the whole time
(no backgrounding), over HTTPS.

That reframes everything: this is **not** a rendering bug, **not** a buffering bug, and
**not** a popup blocker. The stream delivered the `consent_required` event on time, React
rendered the modal, Tailwind rendered it visibly. Hypotheses **H1, H2, H3, H5, H6 are all
ruled out by the fact that the dialog appeared and the turn completed.**

### The 189 seconds is the whole story

`CONSENT_TIMEOUT_S` on the deployed build is **180 s**, and an episode of this shape costs
~9 s of real work (one decide step before the prompt, one answer step after). 180 + 9 = 189.

The parked thread is released by **either** decision — approve *or* decline (`server.py:910`).
A decline would have released it in seconds. It waited the **full** timeout, so:

> **The decision never reached the process holding the pending id.** Not late, not
> mangled — absent. Everything else follows from that one fact.

### What I probed against the live deployment (unauthenticated, no content sent)

| Probe | Result | What it rules in/out |
|---|---|---|
| `POST /api/chat/consent`, `Origin: https://agent-chat.oppyai.com` | **401** not authenticated | **`NOIR_PUBLIC_ORIGIN` is configured correctly** — the origin guard is NOT the cause (a wrong host would 403 here) |
| `POST /api/chat/consent`, `Origin: https://evil.example` | **403** cross-origin rejected | the guard works and is reachable; POSTs traverse the proxy fine |
| `POST /api/chat`, bogus origin | **401** (not 403) | **the OLD build is live** — none of yesterday's Tier 1 is deployed |
| `HEAD /` | `nginx/1.26.3`, HTTP/2, `x-accel-buffering: no` | a real nginx fronts it; someone already handled buffering |

### Why the failure is invisible — the deployed UI cannot report it

In the live build, `onConsentSubmit` does `setPendingConsent(null)` **before** awaiting the
POST, and nothing catches a rejection. So a 401, a 403, a 404, a 5xx, and a request that
never fires are **pixel-identical to the user**: the dialog closes, nothing happens, and
three minutes later an answer written without a search arrives. We have been debugging a
UI that is structurally incapable of telling us which of five things went wrong. (Tier 1
fixes exactly this — see §4 — but it is **not deployed**.)

### Ranked causes of "the decision never arrived"

**A. The POST returned an error and the UI swallowed it (most likely).** In order of fit:

- **404 `no such pending consent`** — the request reached a **different process** than the
  one parked on the event. `_pending_consent` is a plain in-process dict (`server.py:104`),
  so *any* second instance behind that nginx upstream breaks consent ~50% of the time,
  and a container bounce (`restart: always`) breaks it 100% for in-flight turns. The
  compose file enforces `--workers=1` for exactly this reason, but nothing enforces
  *one container*. This is the hypothesis that best explains a device-correlated
  failure: a phone on a different network path opens its own connection and can land on
  a different upstream than the desktop's warm keep-alive connection.
- **401** — cookie missing on the second request. Fits Safari's stricter cookie handling,
  but `authedFetch` routes a 401 to `onUnauthorized` → the app drops to the sign-in
  screen, which was not reported. Downgraded, not eliminated.
- **403 `not your consent request`** — only if the session `sub` differed between the two
  requests. Unlikely with one login, but cheap to see in logs.

**B. The POST never left the phone.** iOS-specific and plausible in principle: Radix
focus-traps into the query textarea, so the keyboard is up; dismissing it resizes the
visual viewport and the classic iOS result is a first tap that lands somewhere other than
where the finger started. Note this predicts the tap hits the **overlay** → `onCancel` →
an explicit *decline*, which would have released the park in seconds. **It didn't**, so
this is not what happened here — but it is worth keeping in mind as a second, real bug.

**C. Structural fragility that makes all of the above worse.** During the 180 s park,
**zero bytes flow** on the streaming response. nginx's default `proxy_read_timeout` is
60 s; the answer did arrive at 189 s, so the timeout must be configured long — but the
demo is one nginx default away from also losing the stream itself. Tier 1's 5 s heartbeat
removes that.

### The decisive test — available right now, no deploy needed

The consent POST is a normal request, so **uvicorn's access log already recorded its
outcome**. On the AWS box:

```bash
docker logs noir-demo 2>&1 | grep -i "chat/consent"      # status code per attempt
docker ps                                                # HOW MANY app containers? uptime?
```

- `... "POST /api/chat/consent HTTP/1.1" 404` → **cause A**, wrong process or a restart →
  check `docker ps` for a second container / a recent bounce, and the nginx `upstream`
  block for more than one `server` line.
- `... 401` / `... 403` → cookie or session identity; the status names which.
- `... 200` → the decision *did* land and the bug is downstream of consent (then the
  parked thread and the POST are in different processes, or the event was set on a slot
  that had already timed out — the log timestamp vs the turn's start settles it).
- **no matching line at all** → the request never reached the server: cause B, or the
  phone's network dropped it.

`docker ps` is worth running regardless: if it shows more than one app container behind
that nginx, consent is broken **by design** on this deployment and no client-side fix will
help.

### What to do, in order

1. **Read the logs above.** One command decides between three families of cause.
2. **Deploy Tier 1.** It is written, tested (376 passing) and unshipped. It does not
   guess at the cause — it makes the failure *self-reporting*: the dialog stays open,
   shows the actual HTTP error, and offers **Retry**; the timeout drops 180 s → 60 s and
   announces itself as "search declined — no consent received". One retest then produces
   a status code instead of a mystery.
3. **If `docker ps` shows >1 instance:** pin nginx to a single upstream (or add sticky
   sessions) as an immediate fix, and treat Tier 2 as mandatory.
4. ~~Ship Tier 2~~ **DONE 2026-08-13 (§4).** The poll fallback + ack removes the
   *delivery* failure class (lost, buffered or dropped events). It does **not** repair a
   multi-instance deployment — pending state is per-process, so a poll can hit the wrong
   backend exactly as a decision can. There it only makes the fault legible: a decision
   carrying a foreign instance id now returns **409** naming the routing problem. Fixing
   it needs one backend, sticky routing, or shared state — which is why step 3 above is
   still the decisive check.
5. **Two follow-ups Tier 1 exposed:**
   - A timed-out consent and a user's real "Cancel" record the *same* audit reason
     ("search declined by the user", `tools/search_tool.py:148`). Give the timeout its own
     reason so the trace panel distinguishes "user said no" from "we never heard back".
   - Shortening the timeout to 60 s makes it possible for the dialog to still be open when
     the episode gives up. Needs a `consent_expired` event so the modal closes with an
     explanation instead of vanishing.

### One caveat about the original report

The boss said "no popup"; the phone shows "popup, then accept does nothing". Those may be
the **same** failure described differently (in the deployed build, accepting closes the
dialog instantly, so a user who blinked would report never seeing it) — or two genuinely
different problems. The phone evidence is first-hand and specific, so it is the one to
trust; if the boss's browser really never showed the dialog, re-check §2 H1/H3 for him
specifically **after** Tier 1 is deployed.

---

## 0. TL;DR *(original analysis, 2026-08-12 — superseded above where they conflict)*

1. **It is not a popup blocker.** There is no browser popup anywhere in this app.
   `grep -rn "window.open" web/src` returns **nothing**. The "popup" is an in-DOM React
   modal (Radix `Dialog`, `web/src/components/ConsentDialog.tsx`, mounted unconditionally
   at `web/src/App.tsx:316`). A popup blocker cannot suppress a `<div>`. Whatever broke,
   this hypothesis is dead on arrival — and worth knowing before spending a day on it.
2. The dialog is driven **entirely by one NDJSON event** (`consent_required`) arriving on
   the open `/api/chat` response stream (`web/src/runtime.tsx:310`). If that byte never
   reaches JS, there is no dialog — and no error either.
3. Meanwhile the server has **parked a thread** on a `threading.Event` for
   `CONSENT_TIMEOUT_S = 180 s` (`api/server.py:910`). That is the "infinite loop": dead
   air, no UI, no error, repeated once per search the agent wants. Two searches in one
   episode = 6 minutes of nothing.
4. So the real question is narrow: **why didn't that one line of NDJSON get to Safari, or
   why didn't the answer get back?** Six candidate causes below, ranked, each with a
   discriminating test.
5. Regardless of which one it is, the design has a **structural fragility worth fixing
   anyway**: consent depends on a long-lived stream both delivering *and* the client
   answering out-of-band, with no ack, no heartbeat, no retry, and no visible error.

---

## 1. How the mechanism actually works today

```
POST /api/chat  ──► FastAPI StreamingResponse(media_type="application/x-ndjson")
                    worker thread runs the episode, pushes events onto a queue
                    ...
   loop wants to search
        └─ on_consent()  server.py:885
             ├─ emits  {"type":"consent_required", pending_id, query, ...}
             └─ ev.wait(timeout=180)     ← THREAD PARKS HERE
                                              ▲
browser: streamChat() reads res.body.getReader()   │
         ev.type === "consent_required" → setPendingConsent(...)  → modal renders
         user clicks → POST /api/chat/consent (a SEPARATE request) ─┘ sets the Event
                                              (guarded by check_origin)
         parked thread resumes, search runs, stream continues to "final"
```

Three independent things must all work: (a) chunked delivery of a **tiny** JSON line on
an open response, (b) the modal actually rendering, (c) a **second, origin-guarded,
cookie-authenticated POST** landing. Safari can plausibly break any of the three, and the
failure signature of all three is the same to a user: nothing happens.

Two amplifiers already in the code:

- **`web/src/runtime.tsx:381-399`** — `onConsentSubmit`/`onConsentCancel` call
  `setPendingConsent(null)` **before** awaiting `submitConsent(...)`, and the await has
  **no try/catch** (`App.tsx:318` fires it as `void`). If that POST 401s/403s/500s, the
  dialog is already gone, the rejection is swallowed as an unhandled promise, and the
  server stays parked. That is literally "no solution available to the user".
- **`/api/chat` has no `check_origin` dependency, but `/api/chat/consent` does**
  (`server.py:1018`). So there is a live, asymmetric failure mode where chatting works
  perfectly and only consent is rejected — see H4.

---

## 2. Ranked hypotheses

### H1 — WebKit buffers the NDJSON stream, so `consent_required` never arrives *(top suspect)*
`StreamingResponse(stream(), media_type="application/x-ndjson")` (`server.py:1008`) is
sent with **no `Cache-Control: no-transform`, no `X-Accel-Buffering: no`**, and the first
chunks are tiny (a `start` line is ~60 bytes). WebKit has a long history of not handing
fetch-stream chunks to JS until a buffer threshold is reached or the content type is one
it treats as streamable; Chromium flushes far more eagerly. If nothing flushes, the
consent line sits in a buffer while the server waits 180 s for an answer that cannot come.

**Signature:** the boss saw *nothing at all* stream — no "step 1 …" status, no thinking
text, no progressive tokens — for the whole turn, and then (after ~3 min) either an
answer appeared all at once or the turn died. **Ask him this first; it settles a lot.**

### H2 — The fronting reverse proxy buffers it
`docker-compose.prod.yml` documents an **off-box proxy** ("Kai's URL proxy") in front of
port 8732. Proxy response buffering produces the exact same signature as H1. It is
usually browser-independent, *but* not always: HTTP/2 vs 1.1 and `Accept-Encoding`
negotiation differ between Safari and Chrome, and a proxy that gzips on the fly will
buffer. Cannot be dismissed just because Chrome worked.

### H3 — Tailwind v4 / modern CSS floor: the dialog renders but is invisible
`web/src/index.css` is Tailwind v4 with an **`oklch()`** design-token palette. Tailwind
v4's stated support floor is **Safari 16.4+** (it relies on `@property`, `color-mix()`,
cascade layers). On Safari 15.x–16.3 the token variables degrade and elements can render
transparent, unpositioned, or behind the overlay. The event arrives, React sets state,
the modal mounts — and the user sees nothing.

**Signature:** the rest of the page also looked subtly wrong (colors, spacing, buttons),
and `document.querySelector('[role=dialog]')` would find a node in the inspector.

### H4 — The consent POST is rejected (origin or cookie), silently
Two concrete ways:
- **Origin:** `check_origin` (`api/guards.py:52`) only allows localhost plus hosts listed
  in `NOIR_PUBLIC_ORIGIN`. If the boss reached the app on a hostname not in that list
  (proxy alias, `www.`, a different tunnel URL, an IP instead of the name), the consent
  POST 403s while `/api/chat` — unguarded — keeps working.
- **Cookie:** prod sets `NOIR_AUTH_COOKIE_SECURE=true`. Over plain HTTP that cookie is
  never stored, and Safari's ITP is markedly stricter than Chrome's about cookies on
  non-TLS origins and bare-IP hosts. Result: 401 on the consent POST.

**Signature:** the dialog **does** appear, clicking "Search & Continue" does nothing
visible, then ~3 min of dead air. If the boss never saw the dialog at all, this is not it
(but fix it anyway — it is a real bug on the same path).

### H5 — A secure-context / version-gated JS API throws before anything happens
`crypto.randomUUID()` is called at `runtime.tsx:255, 261, 465` — it is **secure-context
only** (absent on `http://` non-localhost origins) and needs **Safari 15.4+**. If it
throws, `runTask` dies before any request is issued. Similarly, if `res.body` is
undefined (pre-14.1 WebKit, or some content-blocker shims), `streamChat` throws
`no response body` — that one at least surfaces as `Error: no response body` in the bubble.

**Signature:** sending a message does nothing at all, or an inline `Error:` string.

### H6 — iOS/low-power tab suspension kills the parked stream
On iOS every browser is WebKit, and a backgrounded tab (or Low Power Mode, or Lockdown
Mode) can suspend an in-flight fetch stream. Reading a 5-line privacy disclosure and
tabbing away is enough to blow the 180 s window. Contributing factor, not a root cause.

---

## 3. Diagnostics — the order I'd actually run them

### Step 0 — five questions to the boss (free, highest information)
1. Safari version + macOS/iOS version (Safari ▸ About).
2. The **exact URL** he used — `http` or `https`, which hostname.
3. On a *non-search* question, did text appear **word by word**, or all at once at the end?
   *(Separates H1/H2 from H3/H4/H5.)*
4. Did the page itself look normal — colors, buttons, sidebar? *(H3.)*
5. Did any dialog flash up at all before the hang? *(H4 vs the rest.)*

### Step 1 — prove where the buffering is (H1 vs H2)
Add a throwaway probe route that streams a timestamped line every 250 ms for 10 s with no
other machinery, then open it in each browser and watch:

```python
@app.get("/api/debug/stream-probe")           # remove before public launch
def stream_probe():
    def gen():
        for i in range(40):
            yield json.dumps({"i": i, "t": time.time()}) + "\n"
            time.sleep(0.25)
    return StreamingResponse(gen(), media_type="application/x-ndjson")
```

Matrix — run all four cells:

| | direct `http://box:8732` | through the public proxy URL |
|---|---|---|
| **Chrome** | | |
| **Safari** | | |

- Incremental everywhere except Safari → **H1**.
- Batched through the proxy in both browsers → **H2**.
- Also run `curl -N <url>` from the box and from outside: proves the server itself flushes
  (it does — the generator yields per event) and isolates the network path.

Variant worth testing in the same pass: same probe with `media_type="text/event-stream"`
and with a 2 KB whitespace pad as the first chunk. If either makes Safari incremental,
that *is* the fix.

### Step 2 — real WebKit locally, no Mac needed
Playwright ships a genuine WebKit build that runs on Linux/WSL:

```bash
cd web && npx playwright install webkit
```

Write one e2e (`web/tests/consent.webkit.spec.ts`) that: signs in against the stub
backend, sends a query that forces a search, and asserts (a) `[role="dialog"]` becomes
visible within 15 s, (b) clicking "Search & Continue" issues `POST /api/chat/consent`
that returns 200, (c) the turn completes. Run it against `--project=webkit` and
`--project=chromium`. This is the regression test that keeps the bug fixed — and it will
reproduce H1/H3/H5 if any of them is real. (It will *not* reproduce H2; that needs the
real proxy.)

For H3 specifically, WebKit-in-Playwright tracks current Safari, so it will **not**
reproduce a Safari-16.3 CSS failure. That one needs the boss's actual version number
(Step 0 Q1) or a BrowserStack/real-device check.

### Step 3 — a self-serve diagnostics page
Add `/diagnostics` (static, host-local) that prints: UA string, `isSecureContext`,
`typeof crypto.randomUUID`, `!!Response.prototype.body`, `CSS.supports('color','oklch(1 0 0)')`,
`CSS.supports('at-rule','@property')`, the origin the page was loaded from, and a live
stream-probe readout with per-chunk arrival timestamps. Then any future "it doesn't work
on my machine" is one link instead of a debugging session. This costs ~50 lines and pays
for itself the first time it is used.

---

## 4. Fixes

### Tier 1 — DONE 2026-08-13 (cheap, low risk, help several hypotheses)

Shipped in `api/server.py`, `web/src/runtime.tsx`, `web/src/components/ConsentDialog.tsx`,
`web/src/App.tsx`, `web/src/api.ts`; pinned by `tests/test_stream_delivery.py`
(4 new tests, suite 372 → **376 passing**), `tsc --noEmit` and `npm run build` clean.
Verified against a live uvicorn: response headers carry `no-transform` +
`X-Accel-Buffering: no`, and the first line is the padded `start` event.

- ✅ **(1)** anti-buffering headers + 2 KB pad + 5 s heartbeat (`STREAM_HEARTBEAT_S`,
  `STREAM_PAD`, both env-overridable). The pad rides *inside* the `start` event so every
  line stays valid NDJSON; heartbeats are `{"type":"heartbeat"}`, contentless.
- ✅ **(2)** the consent dialog no longer closes before its POST lands — busy state,
  disabled buttons, Esc/overlay dismissal ignored while in flight, inline error + a
  **Retry** button on failure.
- ✅ **(3)** `CONSENT_TIMEOUT_S` 180 → **60 s** (`NOIR_CONSENT_TIMEOUT_S`), and the
  timeout now emits `status: "search declined — no consent received"` instead of silence.
- ✅ **(4)** `check_origin` added to `/api/chat`, so it can no longer succeed while
  `/api/chat/consent` alone 403s. ⚠️ **Still a config action for you:** confirm
  `NOIR_PUBLIC_ORIGIN` on the AWS box lists the exact host the boss browses to — with the
  guard now on both routes, a wrong value fails the whole chat loudly rather than only
  breaking search (which is the intent, but it *will* be loud).

Original descriptions kept below for reference.

1. **Make the stream unbufferable.** On the `/api/chat` `StreamingResponse`:
   `Cache-Control: no-cache, no-store, no-transform`, `X-Accel-Buffering: no`,
   `Connection: keep-alive`, and **pad the first chunk** (e.g. 2 KB of spaces, or a
   `{"type":"pad"}` line the client ignores) so no intermediary is waiting for a buffer
   to fill. Also **emit a heartbeat line every 5 s** while the episode runs — this both
   forces flushes and stops idle-connection timeouts at the proxy.
2. **Never lose a consent click.** In `onConsentSubmit`/`onConsentCancel`: wrap
   `submitConsent` in try/catch, keep the dialog open with the buttons disabled until the
   POST returns, and on failure show the error inline with a Retry. Right now a failed
   POST is invisible and unrecoverable (`runtime.tsx:381-399`).
3. **Make the deadlock visible instead of silent.** When `ev.wait` times out, push a
   `{"type":"status","text":"search declined — no consent received"}` before falling back,
   and cut `CONSENT_TIMEOUT_S` 180 → 60 s. Three minutes of dead air reads as "broken"; a
   labelled 60 s reads as "declined".
4. **Confirm `NOIR_PUBLIC_ORIGIN` contains the exact host the boss used**, and put
   `check_origin` on `/api/chat` too so the two routes fail together instead of
   asymmetrically (an asymmetric failure is what makes this class of bug so confusing).

### Tier 2 — DONE 2026-08-13

Shipped in `api/server.py` (new module-level `await_consent`, so the route and the
tests exercise the *same* code), `loop/types.py`, `tools/search_tool.py`, `web/src/api.ts`,
`web/src/runtime.tsx`, `web/src/components/ConsentDialog.tsx`; pinned by
`tests/test_consent_delivery.py` (5 tests, suite **381 passing**), typecheck + build clean,
all three new routes verified against a live uvicorn.

- ✅ **`GET /api/chat/pending`** — the prompt is now *readable*, not only pushed. The
  client polls it every 2 s while a turn is running and no dialog is up, so a lost or
  buffered `consent_required` event degrades to "the dialog appears ~2 s late".
  `showConsent` is idempotent by `pending_id`, so whichever path arrives first wins and
  the second never resets a query the user is mid-edit on.
- ✅ **`POST /api/chat/consent/ack`** — the browser confirms a human is looking at the
  prompt. Until that lands the episode waits only `CONSENT_ACK_TIMEOUT_S` (12 s), *then*
  the real 60 s decision window opens. An undelivered prompt now costs ~12 s instead of a
  full minute of dead air. Unknown ids are a no-op: an ack is a hint, never an
  authorization.
- ✅ **`consent_expired` event** — the server says when it has stopped waiting, so the
  modal comes down with the turn instead of lingering with buttons that can no longer do
  anything. (This also closes the regression the 60 s timeout introduced.)
- ✅ **Distinct audit reasons** — `ConsentDecision.reason` now separates "declined by the
  user" (the gate working) from "never acknowledged by the browser" and "expired without
  an answer" (the UI failing). Previously all three read identically in a trace.
- ✅ **Instance stamping** — the prompt carries `INSTANCE_ID`; a decision echoing a
  foreign one gets a **409** naming the load-balancing problem instead of a bare 404.

⚠️ **Honest limit — Tier 2 does NOT fix the multi-instance case.** If nginx is
round-robining across more than one backend, the poll can hit the wrong instance just as
the decision POST can. What Tier 2 buys there is *diagnosis*, not repair: the 409 says
exactly what is wrong. The actual fix is one backend, sticky routing, or shared pending
state — decide that from `docker ps` (§0-REV).

Original description below.

### Tier 2 — the structural fix (removes most of the failure class)

**Do not make consent depend on the stream being readable.** Add a poll fallback:

- `GET /api/chat/pending` → returns the caller's current pending consent (or `null`).
- The frontend polls it every 2 s **while a turn is running and no consent has been shown**.
- The modal renders from whichever source arrives first (stream event or poll), keyed by
  `pending_id` so it can never double-show.

With this, a fully buffered stream degrades to "the dialog appears ~2 s late" instead of
"the product is broken on this browser". It is ~40 lines server-side plus a small
`useEffect`, and it also covers H2 and H6, which no header tweak can fully solve.

Optional companion: **client ack.** The client acks receipt of `consent_required`; if no
ack arrives within ~10 s, the server stops waiting and proceeds without search. Turns a
3-minute hang into a 10-second graceful degrade.

### Tier 3 — supported-browser posture

- Declare a floor (**Safari 16.4+ / iOS 16.4+**, driven by Tailwind v4) in the README, set
  a matching `browserslist`/Vite `build.target`, and render a one-line banner when
  `!isSecureContext`, `!Response.prototype.body`, or `!CSS.supports('color','oklch(1 0 0)')`.
- Replace bare `crypto.randomUUID()` with a `uuid()` helper that falls back to
  `Math.random`-based ids — these are UI keys, not security material, and it removes a
  hard secure-context dependency for zero benefit lost.
- Serve the demo over **HTTPS** with the hostname registered in `NOIR_PUBLIC_ORIGIN`.
  That single change resolves the cookie half of H4 and all of H5, and it is required for
  a public launch anyway (see `docs/public-launch-plan.md`).

None of the above touches the privacy boundary: no new egress, no new destination, no
content logged. The heartbeat/pad lines carry no content, and the poll route is
same-origin and host-local, exactly like `/api/chat/consent` (CLAUDE.md §2).

---

## 5. My prior

H1/H2 (stream buffering) ≈ 55%, H3 (Tailwind v4 vs an older Safari) ≈ 20%, H4 (origin /
Secure-cookie on the consent POST) ≈ 15%, H5/H6 ≈ 10%. Step 0's third question ("did text
stream word by word?") splits that 55% off in one message, so ask it before building
anything.

The popup-blocker theory is 0%: there is no popup.
