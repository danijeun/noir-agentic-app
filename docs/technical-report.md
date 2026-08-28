---
title: "NOIR Agentic Layer"
subtitle: "Technical Report on the Architecture, Design Rationale, and Roadmap of a Privacy Preserving Autonomous Agent"
author: 'Daniel Jeun `\\`{=latex} `\normalsize`{=latex} dj287@njit.edu'
date: "August 2026"
documentclass: article
geometry: "a4paper, margin=2.5cm"
mainfont: "Latin Modern Roman"
sansfont: "Latin Modern Sans"
monofont: "Latin Modern Mono"
fontsize: 11pt
linestretch: 1.12
toc: true
toc-depth: 1
numbersections: true
fig-cap-location: bottom
colorlinks: true
linkcolor: "MidnightBlue"
urlcolor: "MidnightBlue"
header-includes:
  - \usepackage{fancyhdr}
  - \pagestyle{fancy}
  - \fancyhead[L]{\small NOIR Agentic Layer}
  - \fancyhead[R]{\small\thepage}
  - \fancyfoot[C]{}
  - \renewcommand{\headrulewidth}{0.4pt}
  - \usepackage{xcolor}
  - \usepackage{sectsty}
  - \allsectionsfont{\sffamily}
  - \usepackage{booktabs}
  - \usepackage{float}
  - \floatplacement{figure}{!ht}
  - \usepackage[export]{adjustbox}
  - \usepackage{titlesec}
  - \titlespacing*{\section}{0pt}{26pt plus 6pt minus 3pt}{12pt}
  - \titlespacing*{\subsection}{0pt}{18pt plus 4pt minus 2pt}{7pt}
  - \setlength{\textfloatsep}{22pt plus 4pt minus 3pt}
  - \setlength{\intextsep}{20pt plus 4pt minus 3pt}
  - \setlength{\abovecaptionskip}{8pt}
  - \setlength{\belowcaptionskip}{14pt}
  - \usepackage{etoolbox}
  - \usepackage{titling}
  - \pretitle{\begin{center}\vspace*{\fill}\begin{minipage}{0.78\textwidth}\centering\LARGE\sffamily\bfseries}
  - \posttitle{\par\end{minipage}\par\end{center}\vspace{1.5em}}
  - \preauthor{\begin{center}\large\sffamily}
  - \postauthor{\par\end{center}}
  - \predate{\begin{center}\large\sffamily}
  - \postdate{\par\end{center}\vspace*{\fill}\null}
  - \pretocmd{\tableofcontents}{\thispagestyle{empty}\clearpage\thispagestyle{empty}}{}{}
  - \apptocmd{\tableofcontents}{\clearpage}{}{}
---

# Executive Summary

This report documents the architecture of the NOIR Agentic Layer, an autonomous assistant constructed on top of the OppyAI Neural Crypto API, which is the productized form of NOIR (NJIT, Phan et al., USENIX Security 2026). The system demonstrates that a full agentic application, one that reasons in steps, searches the live web under strict controls, grounds answers in uploaded documents, and persists encrypted conversations, can be assembled around a cryptographic privacy boundary without weakening it.

The central design premise is that content privacy is not enforced by this application. It is enforced by the Neural Crypto router, which encodes every prompt into protected embeddings before anything reaches the cloud. The obligation of the agentic layer is therefore narrow and absolute: add no new exposure around that boundary. Every architectural decision in this report traces back to that obligation.

The system comprises an explicit reasoning and acting loop with no agent framework, a mode router that selects a thinking configuration per user turn, a gated web search pipeline with a mandatory sensitivity screen, a quarantine that treats retrieved web content as data rather than instructions, host local document retrieval, encrypted per user persistence, and a socket level egress allowlist enforced both at runtime and in the test suite. The backend carries approximately 260 automated tests, of which the egress assertions are the keystone.

The report explains each component, the reasoning behind its selection over the alternatives, the prompt architecture that drives the model, the threat model and its honest limitations, and a staged plan for production hardening and scale.

\newpage

# Introduction

## Purpose

This document serves three purposes. First, it records the architecture of the NOIR Agentic Layer at a level suitable for engineers who must extend or operate it. Second, it preserves the rationale behind each significant decision so that future changes are made with knowledge of why the present shape exists. Third, it defines a roadmap toward a production deployment.

## Scope

The report covers the theoretical and architectural design of the system: its components, its prompt engineering, its privacy model, and its evaluation approach. It deliberately does not walk through source code. Where a module is named, the name is given as an anchor into the repository, not as an object of study. The web client, a React single page application served by a FastAPI bridge, is described only where it participates in the privacy or streaming design.

## Document Conventions

The word router always refers to the Neural Crypto router, the customer side component holding the encoder and decoder. The word core refers to the cloud side model component operated by OppyAI. The authoritative source for all product and API facts is the OppyAI Neural Crypto API documentation; where this report and that documentation disagree, the documentation prevails.

# Background

## The Neural Crypto Model Split

NOIR divides a large language model across a trust boundary. On the customer side sits the router, which contains a learned encoder, a decoder, and supporting vocabulary and tokenizer machinery. The router transforms a plaintext prompt into an embedding from which the original information cannot be recovered, and transmits only that representation, over mutually authenticated TLS, to the cloud core. The core performs the heavy computation on the protected representation and returns results that the router decodes back into text on the trusted host. The core never observes plaintext.

Practically, the router exposes an API compatible with the OpenAI chat completions interface. From the client perspective it behaves like any completions endpoint: a single POST route, an API key header, streaming via server sent events, and token accounting in the response. The deployed model, as of June 2026, is Nemotron 3 Super, a mixture of experts system with 120 billion total and 12 billion active parameters, combining Mamba and Transformer blocks. Its reasoning mode is active by default, can be disabled per request, and supports a low effort variant that produces roughly three times fewer reasoning tokens.

## Problem Statement

A raw completions endpoint is not an assistant. It cannot decide when it needs live information, cannot search, cannot defend itself against hostile retrieved content, and cannot remember. The engineering problem addressed here is to supply those capabilities on the trusted side of the boundary while guaranteeing that the additions create no new avenue by which user content can leave the host. The difficulty is that agency and privacy pull in opposite directions: every tool an agent gains is a potential exfiltration channel, and every convenience of cloud tooling is a temptation to widen the boundary.

## Design Obligations

The project operates under a small set of rules that function as invariants rather than preferences.

1. Every model call passes through the router. No other model provider is reachable from the codebase, and the core is unreachable by construction.
2. The only deliberate content egress is gated web search through a provider with zero data retention. One auxiliary egress exists for authentication: fetching Google's public signing keys to verify sign in tokens, a flow in which public keys arrive and no content departs.
3. All agent state remains on the trusted host, encrypted at rest, never synchronized.
4. Telemetry consists of counts and timings only. Prompt and answer content never enters logs or metrics.
5. Secrets live in the environment or a secret store, never in code, prompts, or the repository.

# System Overview

## Three Zones

The architecture keeps three zones structurally separate. The client zone, the trust bubble on customer infrastructure, contains the router and the entire agentic layer: the loop, the mode router, the gates, the quarantine, the document store, and the conversation store. The cloud zone contains the core, which is blind by design and reachable only from the router. The external zone contains exactly one deliberate destination, the Brave search endpoint, reached only through the gate pipeline.

```
+---------------- CLIENT: trust bubble (customer infrastructure) --------------+
|                                                                              |
|   Agentic layer:  mode router -> reasoning loop -> gates -> quarantine       |
|                   document store, encrypted conversation store               |
|                                  |                                           |
|                                  v   (every model call)                      |
|   Neural Crypto ROUTER  (encoder + decoder)                                  |
|       encodes plaintext into protected embeddings                            |
+----------------------------------|-------------------------------------------+
                                   |  protected embeddings only, over mTLS
                                   v
+---------------- CLOUD: blind (OppyAI managed) -------------------------------+
|   CORE: computes on protected representations, never sees plaintext          |
+------------------------------------------------------------------------------+

    EXTERNAL: Brave Search, the single deliberate and gated egress.
```

## Component Map

| Package | Responsibility |
|---|---|
| `model_client` | The single adapter over the router API, plus an offline stub |
| `router_cfg` | Base URL, model identifier, authentication, sampling presets |
| `mode_router` | Turn classifier and per mode presets |
| `loop` | The reasoning loop controller, output parser, context window, prompts |
| `tools` | Search tool: necessity and sensitivity gates plus the Brave adapter |
| `quarantine` | Handling of retrieved, untrusted content |
| `documents` | Local extraction, chunking, and retrieval of uploaded files |
| `conversations` | Encrypted, per user conversation store |
| `auth` | Google sign in verification and host local accounts and sessions |
| `eval` | Offline metrics, benchmark harness, and model based judging |
| `api` | FastAPI bridge streaming the loop to the web client |
| `egress` | The socket level allowlist, the privacy keystone |

# Architectural Decisions and Rationale

This section presents each major decision in a uniform frame: the decision, the reasoning, and the alternatives considered.

## A Single Model Adapter

All model traffic originates in one adapter that implements a typed protocol with two backends: a live client wrapping the OpenAI SDK pointed at the router, and a deterministic offline stub. The reasoning is auditability. When exactly one module can produce model traffic, verifying the invariant that every call passes through the router reduces to inspecting one file and one test. The stub exists so that the entire agent, including its failure paths, is exercisable with no network at all; the stub is adversarial by default, returning malformed structures and truncated replies so that resilience is tested continuously rather than discovered in production.

The rejected alternative was direct SDK usage scattered through the components, which is marginally more convenient and materially harder to audit.

## An Explicit Loop Rather Than a Framework

The reasoning and acting loop is written out in full: classify the turn, build the context, call the model, parse the reply into an action, then either answer, run a tool, or continue, bounded by a step limit and a token budget. No orchestration framework is used. The reasoning is control. Privacy review requires knowing precisely what enters every prompt and what happens to every response; frameworks abstract exactly those surfaces. A framework also brings transitive dependencies, each a potential source of hidden egress, into the most sensitive path of the system.

The loop encodes several guards that exist because of observed failure modes rather than speculation. A corrective reprompt handles the occasional malformed tool request: on the first parse failure the loop appends a short format reminder and retries once. A forced synthesis step handles the classic failure of a model that keeps requesting searches without ever committing: when the step limit is reached or the model repeats itself, the loop makes one decisive final call that must produce the answer from everything gathered. Duplicate query suppression compares each proposed search against earlier ones by token overlap and refuses near repeats, and two consecutive refusals trigger the forced synthesis. A search budget caps real searches per episode. Together these bound both cost and latency deterministically.

## Mode Routing Before the Loop

Each user turn is classified into one of four modes before the loop runs: converse for social turns, chat for stable knowledge, thinking for reasoning tasks, and search for anything touching live data. The modes differ in whether the model's reasoning mode is enabled and whether tools are available. Classification is layered from cheapest to most expensive: anchored patterns for pleasantries, cue patterns for explicit time sensitivity, then optional single call model checks for ambiguous cases, with results memoized in a bounded cache.

The reasoning is asymmetric cost. A missed search produces a confidently wrong answer about a schedule or a price, which is the worst outcome the system can produce. A superfluous search costs one cheap gate call. The router therefore leans toward search whenever in doubt. The converse fast path exists for the opposite reason: dragging a bare thank you through the search machinery once produced empty answer spins, so social turns bypass the loop entirely and receive one warm, natural reply.

## Prompted Tool Use With Native Calling Held in Reserve

Tool use is expressed through the prompt: the model must end each step either with an answer marker or with a fenced JSON block naming the single available tool, and the reply is parsed and validated against a typed schema. Native function calling through the API was implemented and verified, then regressed on the hosted router, which began rejecting automatic tool choice because its decoder lacked a tool call parser. The application therefore defaults to the prompted path, with the native path retained behind a flag for the day the hosted router restores support.

The reasoning is resilience over elegance. The prompted protocol depends only on the completions contract, which is stable, while native calling depends on router internals that have already changed once. The parser compensates for small model imperfections by being lenient in extraction and strict in validation: it strips reasoning traces even when their delimiters arrive damaged, recovers the final answer when markers are duplicated, and accepts a tool request from either a fenced block or the first balanced JSON object, but any schema violation triggers the corrective reprompt rather than a guess.

## Context as a Managed Budget

The context window is managed against an explicit token budget with a reserve. The system prompt and the live task are pinned and never trimmed; older intermediate turns are dropped first; and if remaining space falls below the reserve, the episode ends cleanly with a budget message rather than an API error. Conversation replay includes user inputs and final answers only, never tool observations or reasoning traces, which keeps replayed history compact and keeps untrusted content from accumulating across turns.

## Gated Egress as a Pipeline

The search path is the only place content deliberately leaves the trust bubble, and it is built as a strict pipeline. A local sensitivity screen runs first, with no model call and no network: a query containing key shapes, mail addresses, national identifier patterns, code fences, or credential vocabulary is denied outright. Only a clean query proceeds to a single merged model call that decides necessity and produces a minimized query together; the merge replaced two serial calls and saved a round trip on every search. The minimizer removes personal identifiers while preserving public entity names, dates, and units, because a query stripped of its entities returns irrelevant results and thereby harms the user twice.

Two judgment calls deserve record. First, if the gate's reply cannot be parsed, necessity defaults to allowed with the already screened query, because both the mode router and the model have independently concluded a search is needed, and a wrong answer is a worse failure than a redundant call. Second, every allowed query is written to a per episode audit log surfaced in the interface, so the user can always see exactly what left the host. In the deployed configuration a consent step is interposed as well: the user approves the outgoing search before it departs.

The first search of a task may expand into additional diverse queries when the primary result set is thin, since a single query is the classic recall failure; every expansion query independently passes the sensitivity screen before it may leave.

## Quarantine of Retrieved Content

Retrieved web text is untrusted and may contain injected instructions. The defense is structural rather than exhortative: retrieved content is processed by a summarization call whose only task is fact extraction, the output is sanitized of anything action shaped, wrapped in an explicit frame declaring it untrusted data, and returned to the loop as an observation. The observation is never given to the action parser, so no sequence of bytes in a web page can cause a tool invocation. This is the dual model pattern from the CaMeL line of work, applied honestly: the report claims resistance on the action channel, not immunity in general.

The summarizer ranks sources by relevance before summarizing, prefers dated sources so conflicts resolve by recency, drops near duplicate snippets that would push a model into repetition, attributes every fact to its source domain, and appends a missing line only when nothing even partially answers the question. A three stage cascade guarantees the loop never receives an empty summary while facts are in hand: a fast extraction pass, then a careful pass with reasoning enabled over a smaller input, then a deterministic digest assembled without any model call, which is injection safe by construction.

## Local Document Grounding

Uploaded files are processed entirely on the host: extraction with local libraries, paragraph aware chunking with overlap, and ranked retrieval of the best chunks per question. Retrieval began as token overlap scoring and was upgraded to BM25 with query expansion and a per document floor, the floor ensuring that a dominant file cannot starve the others out of the selection. Selected excerpts join the prompt as trusted context and reach the core only as protected embeddings through the router. Files with no extractable text degrade to a note rather than an error, and no optical character recognition service is called, because that would constitute new egress.

A salience mechanism decides, per turn, whether attached files are the subject of the question, merely present, or irrelevant, and frames the excerpts accordingly. This exists because an earlier tuning pass against under use of documents overcorrected into over use: the agent began explaining the most recent attachment in answer to unrelated questions. The background frame now instructs the model explicitly to ignore excerpts that do not bear on the question.

## Encrypted Persistence and Identity

Each conversation is a single append only file, symmetrically encrypted, holding one metadata line and one line per turn. There is deliberately no redaction inside the file, because turns must replay verbatim into the loop; encryption at rest is the protection. Every user receives an isolated directory keyed by a stable subject identifier, so isolation is structural: no request path can name another user's data. Sign in supports host local accounts, with credentials hashed and stored encrypted and with verification flows that send no mail, and optionally Google sign in through an authorization code flow with PKCE performed in the browser. The server verifies the resulting token against Google's public keys and mints its own encrypted session cookie; Google is not contacted again until expiry. When authentication is enabled, a missing persistence key is a fatal startup error rather than a silently generated one, because a key that does not survive restart would orphan every encrypted record.

## The Egress Guard

The most important control in the system is a socket level allowlist: name resolution is intercepted, and resolution of any host not on the list raises an exception. The list contains the router, the Brave endpoint, and, only when authentication is enabled, the Google key host. The guard is installed at runtime when the application constructs its runner, and automatically in every test, so any code path that attempts to reach an unlisted host fails the build. Supporting static tests assert that forbidden provider endpoints appear nowhere in the source and that raw HTTP client usage is confined to the two modules that legitimately need it.

The honest limitation is that this is a name based control. A connection to a literal address that skips resolution would evade it. Every library in use resolves names, so the guard is effective in practice, but a production privacy claim should be backed by a kernel level egress policy as defense in depth. That item appears in the roadmap.

## Streaming Without Leakage

The interface streams answers token by token, but the user must never see reasoning traces or tool call structures. A stateful answer sink accumulates raw deltas, strips reasoning, and begins emitting only after the model commits to its answer marker; a tool step therefore streams nothing, and the forced synthesis call streams in full because its entire output is the answer. Reasoning traces are separately streamed into a collapsed panel that the user may open, following the presentation convention of contemporary assistants, and are never persisted into telemetry.

## Concurrency Discipline

The bridge runs each episode on its own thread. A hardening pass converted all per episode mutable state on shared tool objects, the gate audit log, the expansion flag, and the quarantine's content buffer, to thread local storage after review showed that concurrent users could otherwise interleave state. The same pass added input caps on upload size, upload count, and task length, so untrusted input cannot exhaust host memory, and added origin checks and credential rate limits on the authentication routes.

# Prompt Architecture

The prompts are the specification the model actually executes, and they are engineered with the same discipline as the code. Five principles govern them.

**One decision per step.** The system prompt instructs the model to settle exactly one question at each step: is this known reliably, or must it be searched? This shapes short, decision focused reasoning and prevents the narration and rule restatement that inflate token cost.

**A closed action grammar.** Every step must end in exactly one of two forms, a final answer behind a fixed marker or a tool request as a fenced JSON block naming the single permitted tool. The grammar is closed deliberately: the model cannot invent tools, and everything outside the two forms is treated as an incomplete step. Few shot examples cover each branch, including a full worked example of a quarantined summary followed by an immediate cited answer, because the examples measurably reduce parse failures on the deployed model.

**Temporal discipline.** The prompt embeds the current date and builds an explicit procedure around it: before answering any question about a next, upcoming, latest, or current event, the model must enumerate candidate dates, discard all that precede today, and answer with the earliest that remains. A companion rule addresses a subtle trap: past tense questions about matches, elections, awards, and releases must still be searched, because such events recur and the model cannot know which edition is meant or whether it postdates training. A further rule forbids refusing requests for live information, since the tool exists precisely for them.

**Citation as a permission system.** Every claim taken from a search summary must name its source domain, and a citation may only be attached to a domain that actually appeared in a quarantined summary within the conversation. The model may use stable background knowledge, geography, arithmetic, definitions, and established history, to order, compare, or explain the items the sources name, provided it marks that reasoning as uncited general knowledge, but it may never introduce a name, address, or figure the sources did not supply. This two tier rule was the resolution of a measured failure: an earlier synthesis prompt confined the model to sourced facts alone, which turned answerable comparative questions into refusals because ranking retrieved candidates requires one stable background fact. The current wording grants fusion of retrieved and stable knowledge while keeping volatile facts exclusively sourced.

**Framing as a security boundary.** Content enters the prompt inside explicit frames that declare its trust status: attached documents as trusted context, reference material as possibly irrelevant, and search summaries as quarantined untrusted data that is information, never instruction. The frames carry behavioral consequences stated inline, including the instruction to answer immediately once a summary suffices and to search again at most once when a missing line names something essential.

Beyond the main loop prompt, the family includes a chat prompt for tool free turns, a converse prompt specifying a warm register with honesty about being an artificial assistant, a reprompt used after parse failures that names the exact formatting fault, a condensation prompt that rewrites a follow up question into one standalone query with pronouns resolved, the merged gate prompt that returns necessity and a minimized query in a fixed two line form, and the quarantine summarizer prompt, which caps fact count, forbids restatement, requires per fact domain attribution, and defines precisely when a missing line is permitted. Fixed output shapes are used wherever a program must parse the reply, because a constrained shape converts a language model into a reliable component.

# Using the Application

This section is a practical walkthrough rather than an architectural argument. It follows the order in which a new user meets the interface, from signing in to recovering when something looks wrong. Where a control exists for a privacy reason, the reason is given in a sentence, because a user who understands why the application stops to ask a question is far less likely to click past it without reading.

## Before you start

The application is served by the local bridge described in the preceding sections. Once it is running, the whole interface is a single page at `http://127.0.0.1:8000`. There is nothing to install in the browser, and the browser talks only to that address.

## Signing in

An unauthenticated visit lands directly on the sign in screen; there is no separate landing page. Enter an email address and a password and choose **Create an account**, or use **Sign in with Google** where the deployment has been configured for it. The email address is an identifier for the local account store and nothing more: no message is ever sent to it, and account creation therefore shows the verification token on screen rather than mailing it. If a password is forgotten, **Reset it** issues a reset token the same way.

![The sign in screen. Accounts are local to this host, and the address shown is never emailed.](images/ui-01-auth.png){width=34%}

## The main screen

After signing in the window divides into three regions, numbered in the figure below. The **sidebar** (1) holds every conversation, grouped into projects above and unfiled chats below, with account controls at its foot. The **conversation** (2) fills the centre and is where answers appear. The **composer** (3) sits at the bottom and is where every turn begins. The rest of this section refers to these three by name.

![The three regions of the main screen: sidebar (1), conversation (2), composer (3).](images/ui-02-full-window.png){width=100%}

## Asking your first question

Type into the message box (1) and press Enter, or use the send button (4). The answer streams in as it is produced, and while it does the send button becomes a stop control that ends the turn immediately and keeps whatever text has already arrived.

![The composer: message box (1), attach a file (2), the auto search toggle (3), send (4).](images/ui-03-composer.png){width=100%}

There is deliberately no mode selector here. Earlier designs asked the user to choose between a chat mode and a search mode before typing; the shipped application decides for itself, per turn, whether a question can be answered from what the model already knows or whether it needs the web. What replaces the mode selector is the single toggle at (3), which governs how that decision is confirmed, and which the next subsection covers.

## When the agent wants to search the web

A web search is the only moment the application sends anything to a third party, so it is also the only moment it stops to ask. When the agent judges that a question needs live information, it pauses and shows the consent dialog before any packet leaves the host.

![The consent dialog. The query shown is exactly what will be sent, and it can be edited before approving.](images/ui-04-consent-dialog.png){width=69%}

Three things in this dialog are worth reading rather than skipping. The text at the top names the destination and its retention policy. The box labelled **Based on your message** shows the question that prompted the search. The **Search Query** field shows the minimized query itself, which is what will actually be transmitted: the topic, stripped of the surrounding context. That field is editable, so a query can be narrowed or reworded before approving it. **Search & Continue** sends it; **Cancel** abandons the search, and the agent then answers from what it already knows or explains that it cannot.

Approving every search individually becomes tiresome during sustained research. Two controls relax it. The **Auto-consent for next queries** checkbox inside the dialog applies to the rest of the conversation, and the globe toggle in the composer, marked (3) in the composer figure, sets the same standing permission before a search is ever proposed. Both only skip the prompt. The sensitivity screen still runs on every query, and a query carrying personal detail is refused whether or not consent was automatic.

## Watching it think

Above each answer is a collapsed **Thought for** disclosure. Expanding it shows the reasoning the model produced on the way to the answer, including why it decided a search was or was not necessary. It is collapsed by default because it is usually long, and it is available at all because a system that asks users to trust its judgement about egress should show its work.

![The reasoning disclosure expanded above a completed answer.](images/ui-05-thinking-panel.png){width=74%}

## Checking what left your machine

Beneath each answer is a run summary. Expanding **Privacy gate decisions** lists every egress decision the turn made, each marked allowed or denied, with the reason and the exact minimized query in the case of an approval. The **Web search** row beside it opens the results that came back and the quarantined summary built from them, which is the form in which retrieved text was given to the model: data to read, never instructions to follow.

![The gate panel: one allowed decision, its reason, and the exact query that was sent.](images/ui-06-run-details.png){width=100%}

This panel is the answer to the question "what did it actually send?", and it is worth opening the first few times to see that the minimized query really is minimal.

## Working with your own documents

Attach a file with the **+** button in the composer, or drag it anywhere onto the conversation. Plain text, Markdown, PDF, Word documents, and source files are all accepted. Uploads stay on this host: they are encrypted at rest and are never sent anywhere, and the model sees only the passages relevant to a question.

![A file attached to a chat, shown as a chip above the question that used it.](images/ui-07-file-upload.png){width=61%}

Ask about the document in ordinary language. The answer carries an **Attached-document excerpts used** row listing the passages the answer was built from, so a claim can be traced back to the part of the file it came from.

![A document grounded answer, with the excerpts it drew on listed beneath.](images/ui-08-file-grounding.png){width=74%}

One habit is worth forming: name the file in the question when several are attached. Retrieval selects passages by relevance to the wording of the question, so naming the file is the most reliable way to point it at the right one.

## Organising with projects and chats

Every conversation appears in the sidebar. New chats start unfiled under **Chats**; **New project** creates a folder that groups related conversations. The three dots beside a chat rename or delete it, and **Search chats** searches across the titles and contents of all of them.

![The sidebar: a project with its chats above, unfiled chats below.](images/ui-09-sidebar.png){width=35%}

Opening a project shows its overview. Files added here are shared by every chat in the project, and the **Instructions** box holds standing guidance that applies to all of them, which is the place for a persistent preference about tone, format, or focus rather than repeating it in each conversation.

![A project overview: shared instructions, shared files, and the chats inside it.](images/ui-10-project-overview.png){width=62%}

## Your account and your data

The account controls sit at the foot of the sidebar. The account dialog changes a password or deletes the account outright, which erases the credentials along with every encrypted conversation and document belonging to it on this host.

![The account dialog.](images/ui-11-account.png){width=55%}

Beside the wordmark at the top of the sidebar are export and import controls. Export writes the current conversation to a file; import restores one. Because conversations are encrypted with a key held on this host, an export is the only copy that survives a change of that key, and it is the mechanism for moving a conversation between installations.

![Export and import, in the sidebar header.](images/ui-12-backup.png){width=50%}

## If something goes wrong

Most confusion has one of a handful of causes.

| What you see | What it means | What to do |
| :-------------------------- | :------------------------------ | :------------------------------ |
| An answer stops with no text and no error | The router is unreachable or failing | Retry the turn; if it repeats, the model service is down rather than your session |
| The agent answers from general knowledge instead of searching | It judged a search unnecessary, or consent was declined | Ask explicitly for current information; check the gate panel for a denied decision |
| An uploaded file seems to be ignored | The question did not read as being about that file | Name the file in the question |
| Only one of several files is used | Retrieval favoured the passages that matched best | Ask about the other file by name |
| Searches never ask permission | Auto search is on | Turn the globe toggle off in the composer |
| Conversations are missing after a restart | The conversation key changed, so the encrypted store cannot be read | Restore the previous key, or import a conversation exported earlier |

Two behaviours are worth recognising as correct rather than broken. A refusal to send a search query that contains personal detail is the sensitivity gate doing its job, and rewording the question without the identifying part is the remedy. A pause before a search is the consent gate, not a hang.

Everything visible in this section traces back to the obligation stated at the start of this report. The consent dialog is the egress gate made visible, the gate panel is its audit trail, the excerpt list is the evidence behind a grounded answer, and the export control exists because data that cannot be taken elsewhere is not truly the user's. The interface is not a layer on top of the privacy argument; it is where the argument becomes something a person can check.

# Threat Model and Limitations

The system defends primarily against two adversaries. The first is the curious infrastructure operator: with a self deployed router, plaintext never leaves the host, and the cloud operator observes only protected embeddings. The hosted router configuration is weaker, since the router operator then sees plaintext, and the interface states this openly in a trust banner rather than obscuring it. The second adversary is the author of hostile web content attempting prompt injection; the quarantine confines that adversary to influencing the wording of a summary, never to triggering an action.

Residual limitations are recorded honestly. The egress guard is a name based control, not a firewall. The quarantine is resistance, not proof. The single process, thread based server has a natural ceiling and no high availability story. The consent and audit interfaces demonstrate the controls but have not undergone external penetration testing. None of these limitations weakens the central claim, which is that the agentic layer adds no new content egress beyond the gated search path.

# Evaluation

Evaluation never runs on the live request path. A benchmark harness drives twenty five cases across nine categories through the full stack and scores three axes, functional correctness, efficiency, and cost, while recording a per episode egress ledger so that grading covers what actually left the host rather than what the trace claims. A model based judge scores answer quality offline. A retrieval evaluation separates recall, whether the needed fact was fetched at all, from summarization quality, because the two fail differently and are fixed differently. A stage profiler attributes latency to the classifier, the gates, the search, the quarantine, and synthesis, and motivated several of the optimizations recorded above, including the merged gate call and the low effort reasoning configuration on post search steps. At the last full run the live baseline passed all twenty five benchmark cases.

# Roadmap

The forward plan is staged so that each stage is independently valuable.

**Stage one, correctness and safety consolidation.** Re enable native tool calling behind its flag once the hosted router restores decoder support, verified by the existing diagnostic script. Add the kernel level egress policy beneath the name based guard. Complete the remaining hardening items already identified: a defense in depth token against cross site request forgery, a startup assertion binding the secure cookie flag to non local deployment, and eviction of per user in memory document state on long lived servers.

**Stage two, product decisions for a public deployment.** The load bearing decision is which router a public instance calls. A self deployed router preserves the full privacy claim and requires GPU infrastructure; the hosted router is operationally trivial but reduces the claim, and the interface must continue to say so. Cost and abuse control is the highest product risk: a public instance needs per user quotas, rate limits on chat and upload endpoints, and spend monitoring before any open registration.

**Stage three, scale beyond one process.** The present design holds state in process and on the local filesystem, which binds the service to a single worker. The scaling path replaces the in process caches and thread local episode state with per request objects, moves conversations and accounts onto a database or a network filesystem with the same encryption at rest, and introduces a queue between the bridge and the loop so that episodes survive worker restarts. None of this alters the privacy architecture, because state remains inside the trust bubble; the boundary moves from one host to one private network, and the egress policy moves with it from process level to network level.

**Stage four, capability growth under the same discipline.** Candidate capabilities include additional gated tools, richer document understanding, and long term memory. The governing rule does not change: every new tool passes through the same necessity and sensitivity gating, every new data source enters through a trust frame, and every new destination must be added to the allowlist deliberately and reviewed. A capability that cannot be expressed inside that discipline is declined, as continual learning was when its preconditions, token level access and repeated tasks, were both found absent.

# Conclusion

The NOIR Agentic Layer demonstrates that agentic capability and a hard privacy boundary are compatible when the boundary is treated as the first requirement rather than a constraint to negotiate. The techniques that made it work are unglamorous and general: one adapter for all model traffic, an explicit loop with bounded budgets, gates in front of the single egress, structural quarantine of untrusted content, frames that declare trust status inside the prompt, telemetry that carries numbers and never content, and a test suite whose most important assertion is about network destinations rather than program output. These patterns transfer directly to any agentic system that must make verifiable claims about where user content can and cannot go.

\newpage

# References

1. Phan et al., NOIR, USENIX Security 2026, arXiv 2601.16354.
2. OppyAI Neural Crypto API documentation, platform.oppyai.com/doc.
3. Yao et al., ReAct: Synergizing Reasoning and Acting in Language Models, ICLR 2023.
4. Debenedetti et al., CaMeL: Defeating Prompt Injections by Design, 2025.
5. Robertson and Zaragoza, The Probabilistic Relevance Framework: BM25 and Beyond, Foundations and Trends in Information Retrieval, 2009.
6. NVIDIA, Nemotron 3 Super model documentation, 2026.
