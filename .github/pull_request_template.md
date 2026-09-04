## What changed

<!-- What this does, and why. If you measured something, put the numbers here. -->

## Privacy checklist

The project's four invariants — see [CONTRIBUTING.md](../CONTRIBUTING.md).

- [ ] All model traffic still goes through `ModelClient`
- [ ] No new egress host — or, if there is one, `egress.py` is updated and the PR explains what it carries
- [ ] Agent state stays host-local and encrypted at rest
- [ ] No prompt, document, or conversation content is logged
- [ ] No secrets, keys, or `conversations_store/` data in the diff

## Testing

- [ ] `pytest` passes
- [ ] `cd web && npm test` passes (if `web/` was touched)
- [ ] Docs updated if behaviour changed
