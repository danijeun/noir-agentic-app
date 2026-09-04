# Documentation

Start with **[ARCHITECTURE.md](ARCHITECTURE.md)** — it explains the trust zones, the
request lifecycle, and where each package sits. Everything else below goes deeper.

## Reference documents

| Document | What it covers |
| --- | --- |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Orientation: trust zones, request lifecycle, package map, extension points. Read this first. |
| [technical-report.md](technical-report.md) · [PDF](technical-report.pdf) | Formal technical report — problem statement, design obligations, and the rationale behind each architectural decision. |
| [agentic-layer.md](agentic-layer.md) · [PDF](agentic-layer.pdf) | Long-form walkthrough of the running system: the model client, mode router, ReAct loop, output protocol, context budget, egress path, and quarantine. |
| [benchmark-and-reinforcement.md](benchmark-and-reinforcement.md) | The 25-case benchmark harness (`eval/benchmark.py`), its three axes, results, and a ranked list of what to reinforce next. |
| [news-retrieval-research.md](news-retrieval-research.md) | Root-cause study of weak "latest news" retrieval and the news-aware routing that fixed it, with the privacy checklist it had to pass. |

## Engineering notes

[`notes/`](notes/) is the working journal: the design and investigation documents written
before each significant change. They are kept deliberately, because on this project the
*reasoning* is often the interesting part — several record a measured result that
contradicted the obvious hypothesis.

They are **point-in-time records, not current documentation.** Where a note and a
reference document disagree, the reference document wins.

| Note | Subject |
| --- | --- |
| [answer-quality-plan.md](notes/answer-quality-plan.md) | Diagnosing refusals on comparative and local queries |
| [answer-batching-plan.md](notes/answer-batching-plan.md) | Batching strategy for answer delivery |
| [chat-ui-plan.md](notes/chat-ui-plan.md) | Phased build-out of the chat UI feature set |
| [document-context-plan.md](notes/document-context-plan.md) | Injecting document context without derailing unrelated turns |
| [edit-resend-plan.md](notes/edit-resend-plan.md) | Edit-and-resend semantics and the `parentId` trap |
| [file-project-ux-plan.md](notes/file-project-ux-plan.md) | Surfacing files as content rather than settings |
| [file-recognition-plan.md](notes/file-recognition-plan.md) | Why uploads were not "seen" by the model, and the fix |
| [markdown-test-plan.md](notes/markdown-test-plan.md) | Markdown fidelity test suite and parser bugs it caught |
| [public-launch-plan.md](notes/public-launch-plan.md) | Gaps between a local demo and a publicly hosted service |
| [qwen-model-plan.md](notes/qwen-model-plan.md) | Migrating to a model that inlines its reasoning trace |
| [safari-consent-plan.md](notes/safari-consent-plan.md) | An iOS consent tap that produced no HTTP request at all |
| [streaming-plan.md](notes/streaming-plan.md) | Where the pipeline stalls and how streaming was smoothed |
| [synthesis-truncation-plan.md](notes/synthesis-truncation-plan.md) | Truncated syntheses and the token budget behind them |
| [thinking-trace-plan.md](notes/thinking-trace-plan.md) | Streaming the live reasoning panel |
| [university-rag-plan.md](notes/university-rag-plan.md) | Exploration of an on-host retrieval corpus |
