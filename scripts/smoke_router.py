"""Manual live smoke test against the real router (not run in CI).
Usage: NOIR_BACKEND=router NOIR_API_KEY=... python scripts/smoke_router.py
Verifies: auth, model id, thinking toggle, streaming, usage surfacing (R1.1)."""
from __future__ import annotations

from noir_agentic_demo.model_client.types import CompletionRequest, Message
from noir_agentic_demo.router_cfg.config import RouterConfig


def main() -> None:
    cfg = RouterConfig()
    print(f"backend={cfg.backend} base_url={cfg.base_url} deployment={cfg.deployment}")
    client = cfg.make_client()
    print(f"healthz: {client.health()}")

    req = CompletionRequest(
        messages=[Message(role="user", content="Reply with the single word: pong")],
        max_tokens=64,
        enable_thinking=False,
    )
    resp = client.complete(req)
    print(f"chat-mode reply: {resp.content!r} finish={resp.finish_reason} usage={resp.usage}")

    req.enable_thinking = True
    resp = client.complete(req)
    print(f"thinking-mode reply (truncated): {resp.content[:200]!r}")

    print("streaming: ", end="")
    for delta in client.complete_stream(
        CompletionRequest(messages=[Message(role="user", content="Count to five.")],
                          max_tokens=64, enable_thinking=False, stream=True)
    ):
        print(delta, end="", flush=True)
    print()


if __name__ == "__main__":
    main()
