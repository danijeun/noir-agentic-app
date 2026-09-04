# Security Policy

This is a research demo, not a production service. It is nonetheless built around a
specific security claim, so security reports are genuinely welcome.

## Reporting a vulnerability

**Please do not open a public issue for a security problem.**

Use GitHub's [private vulnerability reporting](https://github.com/danijeun/noir-agentic-app/security/advisories/new)
(Security → Report a vulnerability). Include what you can:

- what the issue is and where in the code it lives
- the steps or input that reproduce it
- what an attacker gets out of it

Expect an acknowledgement within a few days. I will confirm whether the finding is valid,
agree a fix, and credit you in the release notes unless you would rather stay anonymous.

## What counts as a vulnerability here

The threat model centres on the privacy boundary, so these matter most:

| Class | Example |
| --- | --- |
| **Egress bypass** | Any path that reaches a host outside `noir_agentic_demo/egress.py`'s allowlist, or that evades the guard entirely |
| **Content leakage** | Prompt, document, or conversation content appearing in logs, telemetry, error messages, or an outbound request |
| **Quarantine escape** | Retrieved or uploaded content that manages to *trigger an action* rather than merely being summarized — the prompt-injection boundary in `quarantine/` |
| **Gate bypass** | Reaching the search provider without passing the necessity, sensitivity, and consent gates in `tools/gates.py` |
| **Cross-user access** | Reading another user's conversations, documents, or projects; anything that defeats the per-user partitioning or the Fernet encryption at rest |
| **Auth flaws** | Session forgery, CSRF against the auth routes, rate-limit bypass, token handling errors in `auth/` |
| **Secret exposure** | Credentials reaching logs, the repository, or a prompt |

## Out of scope

- **The Neural Crypto router and core themselves.** This repository is a *client*. Report
  issues in NOIR's cryptography or model split to OppyAI, not here.
- **The hosted-router plaintext exposure.** This is a documented design property, not a
  bug: `api.oppyai.com` sees plaintext, which is why
  [the README](README.md#configuration) recommends self-deploying the router for a faithful
  privacy boundary.
- **Missing production hardening.** Single worker, local state, no abuse controls on shared
  keys — all known and recorded in
  [docs/notes/public-launch-plan.md](docs/notes/public-launch-plan.md).
- Findings from automated scanners with no demonstrated impact.

## For contributors

Two rules, both enforced by tests rather than review alone:

1. **Never commit secrets.** `.env` and every `.env.*` variant are gitignored;
   `.env.example` is the only tracked template and holds placeholders only.
2. **Never add an egress host casually.** Any new outbound destination requires a change to
   `noir_agentic_demo/egress.py`, and that diff is the security review. The egress guard is
   autouse across the whole test suite precisely so this cannot happen by accident.
