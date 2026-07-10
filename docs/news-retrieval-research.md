# Research: richer "latest news" retrieval (news-aware search)

> Status: research + implementation plan (not yet built). 2026-06-22.
> Triggered by: `"tell me the latest AI news"` returning *"the search summary does
> not include any recent AI news items"* even though the agent correctly searched.

## 1. Symptom

The self-deciding agent now correctly decides to search for `"latest AI news"`
(step-1 reasoning + consent + 10 sources). But the answer is a non-answer:

> The search summary does not include any recent AI news items; it only lists
> sources that are not providing current AI news.

The desired behavior is an itemized, dated, **per-claim-cited** digest (Anthropic
export-control suspension, SpaceX/Cursor, Gemini 3.5, FERC grid orders, …).

## 2. Root cause (three compounding factors)

1. **Wrong endpoint for the query shape.** Brave **web** search
   (`/res/v1/web/search`) for a broad `"latest X news"` query returns the news
   *section landing pages* (`reuters.com/technology/artificial-intelligence`,
   TechCrunch's AI category, …). Their `description` field is a generic site
   blurb ("AI News delivers the latest updates in artificial intelligence…"),
   **not** an article headline or body.
2. **No freshness constraint.** We pass no `freshness` param, so evergreen
   landing pages rank over today's articles.
3. **`extra_snippets` is plan-gated.** On free Brave tiers the field is absent,
   so the only per-result text is the generic `description`.

Net: `quarantine.summarize()` is handed source blocks with no concrete facts, so
it (correctly, per its own rules) emits an empty / MISSING summary, and the model
honestly reports "no news items." The pipeline is working as designed — the
*input* is starved.

## 3. Solution space

### Option A — route news/recency queries to the Brave **News Search API** (recommended)

- Endpoint: `https://api.search.brave.com/res/v1/news/search`.
- **Same host** (`api.search.brave.com`) as the web endpoint → already in the
  egress allowlist `{router, brave, google-jwks}`. **No new egress, the egress
  test stays green, the privacy boundary is unchanged.** This is the whole reason
  the option is acceptable.
- Params (confirmed against Brave docs): `q`, `count` (≤50, default 20),
  `freshness` (`pd`=24h, `pw`=7d, `pm`=31d, `py`, or custom range), `country`,
  `search_lang`, `extra_snippets`, `safesearch`, `offset`.
- Response: actual articles — `title`, `url`, `description` (article-level
  snippet), `age` / `page_age` (publish time), `breaking`, source host
  (`meta_url.hostname` / `source`). Be defensive with `.get()` like the existing
  web adapter; exact field names per the API Reference, fall back gracefully.
- Effect: the summarizer now receives real, dated article snippets → it can
  produce the itemized, cited digest. The downstream quarantine/summary code is
  unchanged (it already preserves dates/entities and prefixes the domain).

### Option B — web search + `freshness` + `result_filter=news`

Smaller change: add `freshness=pw` and `result_filter` to the *existing* web
endpoint, which can return a `news` cluster. Less rich than the dedicated news
endpoint (still skewed toward landing pages), but a one-line fallback if the
News API isn't on the account's plan.

### Option C — fetch the article pages (full text) — **rejected**

The desired example's paragraph-level depth most likely comes from a system that
**fetches each article's page**. We deliberately do **not** do this: fetching
arbitrary news domains would add many new egress destinations, **violating the
egress allowlist** that is the demo's privacy keystone (CLAUDE.md §2). It would
require opening the allowlist to arbitrary hosts → off the table. With the News
API we get headline + article snippet + date (a large improvement), not
necessarily full-paragraph depth. Set expectations accordingly.

## 4. "When necessary" — routing web vs. news

We must use news search **only** for recency/headline queries; specific factual
lookups (a single match score, a population figure, a definition) are better
served by web search. Two complementary signals:

1. **Agent-chosen (preferred):** extend `ToolCall` with an optional
   `kind: "news" | "web"` (default `"web"`), parsed via Pydantic. The agent
   already decides *to* search; letting it pick the channel is a natural,
   non-brittle extension. Prompt it in `SYSTEM_PROMPT`: "for current events,
   headlines, or 'latest news' requests, set `\"kind\": \"news\"`; for a specific
   fact use a normal web search." Add the field to the tool-call schema + a
   few-shot.
2. **Cue-word fallback:** if `kind` is absent, detect news-ish queries
   (`news`, `headlines`, `latest`, `recent`, `today`, `this week`) and route to
   news. Cheap, deterministic, no extra egress.

## 5. Implementation plan (concrete)

1. `tools/brave.py`: add `search_news(query, count, freshness="pw")` hitting the
   news endpoint; map `description` + `extra_snippets`, `age=page_age or age`.
   Keep `search()` for web.
2. `tools/types.py`: `ToolCall` gains optional `kind: Literal["web","news"] = "web"`.
3. `loop/parser.py`: surface `kind` from the parsed tool JSON.
4. `tools/search_tool.py`: in `_search_and_summarize`, pick endpoint by
   `kind` / cue-word; pass `freshness` for news. **Gates, consent, quarantine,
   expansion all unchanged** — news content is still untrusted and goes through
   the same dual-LLM quarantine.
5. `loop/prompts.py`: document `kind` in the tool schema + add a "latest news"
   few-shot that sets `"kind":"news"`.
6. `quarantine`: optional — for news, consider raising `MAX_SUMMARY_LINES` so the
   digest can list more items; otherwise unchanged.
7. Tests: news adapter (mock httpx), `kind` parsing/default, routing by
   kind/cue, **egress test stays green** (host unchanged). Live: `"latest AI
   news"` returns an itemized, dated, cited answer.

## 6. Privacy / boundary checklist (CLAUDE.md §2)

- Egress allowlist **unchanged** — news endpoint is the same Brave host. ✅
- Quarantine **unchanged** — news articles are untrusted, summarize-only, never
  parsed for actions. ✅
- Consent modal **unchanged** — still fires before any query leaves the host. ✅
- No page-fetching of arbitrary domains (Option C rejected). ✅

## 7. Verification

- **CONFIRMED live 2026-06-22**: the configured Brave key's plan **includes the
  News endpoint** with `freshness` + `extra_snippets`. `news/search?q=latest AI
  news&freshness=pw` returned 5 real dated articles (foxnews "2 days ago",
  pbs.org "Anthropic disables new AI model…", reuters "Meta/Crusoe deal", cnn
  "14 hours ago", apnews) with article-level descriptions — exactly the input the
  summarizer needs. Option A is viable; Option B fallback not required.
- Manage expectations: News API gives headline + snippet + date depth, not the
  full-paragraph depth of a page-fetching system (Option C, rejected).
