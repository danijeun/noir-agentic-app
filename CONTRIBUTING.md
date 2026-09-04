# Contributing

This is primarily a personal research project, so it has no roadmap for outside
contributors. Issues, questions, and pull requests are still welcome — this guide exists so
that a change you send fits the codebase's constraints.

## Getting set up

Everything runs offline against the stub backend. You do not need an API key.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,web,docs]"
cp .env.example .env        # defaults to NOIR_BACKEND=stub

pytest                      # backend
(cd web && npm install && npm test)
```

## The rules that are not negotiable

The project makes a specific privacy claim, and these four invariants are what make it
true. A change that breaks one will not be merged, however useful it otherwise is. Each is
enforced by tests, not by review alone.

1. **All model traffic goes through `ModelClient`.** Never call an LLM or cloud service
   directly.
2. **No new egress.** The allowlist in `noir_agentic_demo/egress.py` is the complete set of
   hosts this process may reach. Adding one is a deliberate, reviewed act — explain in the
   PR why it is necessary and what it carries.
3. **Agent state stays on the host.** Memory, conversations, documents, and evaluation
   never sync anywhere. Anything persisted is encrypted at rest.
4. **Never log content.** Telemetry is counts and timings — step counts, router-call counts,
   latencies, gate decisions. Never prompts, documents, or answers.

If you are unsure whether something adds exposure, **open an issue and ask rather than
implementing it.** Err toward less.

Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) before your first change. It explains why
each of these exists.

## House style

- **Type everything.** Type hints throughout, Pydantic models at every boundary.
- **Keep the loop readable.** The ReAct controller is written out explicitly rather than
  delegated to a framework, because a privacy argument you cannot audit is not an argument.
  Do not introduce an abstraction that hides the raw request and response.
- **Match the surrounding code** in naming, comment density, and idiom.
- **Test against the stub.** New tests must pass with no network. The egress guard is
  autouse, so an accidental outbound call fails the suite — that is working as intended.
- **Conventional commits** (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`), small
  and focused.

## Pull requests

Before opening one:

- [ ] `pytest` passes
- [ ] `cd web && npm test` passes if you touched `web/`
- [ ] No new egress host, or the PR explains and justifies it explicitly
- [ ] No secrets, keys, certificates, or `conversations_store/` data in the diff
- [ ] Documentation updated if behaviour changed

Describe what changed and why. If you measured something — especially if the measurement
contradicted the obvious hypothesis — put the numbers in the description. Several documents
in [docs/notes/](docs/notes/) exist because a measured result overturned a plausible
assumption, and that is the most valuable thing a change can carry.

## Security

Do not report vulnerabilities through public issues. See [SECURITY.md](SECURITY.md).
