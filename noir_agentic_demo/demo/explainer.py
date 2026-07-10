"""Privacy explainer content: the trust banner and the privacy-boundary zone
diagram surfaced in the demo UI."""

ZONES = """\
```
┌ CLIENT / trust bubble ──────┐
│ Agentic layer: loop, mode   │
│ router, gates, quarantine   │
│ Neural Crypto ROUTER        │
│ (θe + θd) encodes/decodes   │
└──────────┬──────────────────┘
           │ IND-protected
           │ embeddings (mTLS)
┌ CLOUD / blind (OppyAI) ─────┐
│ CORE (θm) computes on       │
│ protected representations   │
└─────────────────────────────┘
External: Brave Search — the
ONE gated egress (query text
leaves; gates minimize it).
```"""

def trust_banner(deployment: str, backend: str) -> str:
    if backend == "stub":
        return "OFFLINE STUB — no network, no privacy claims exercised."
    if deployment == "self":
        return ("SELF-DEPLOYED ROUTER — plaintext stays on this host; only "
                "IND-protected embeddings reach OppyAI's core.")
    return ("HOSTED ROUTER (api.oppyai.com) — convenience demo: OppyAI's "
            "router DOES see plaintext; only their core is blind. "
            "Privacy-faithful mode requires self-deploying the router.")
