"""Router configuration. All connection facts come from env — never hardcode keys."""
from __future__ import annotations

from typing import Literal
from urllib.parse import urlparse

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from noir_agentic_demo.model_client.types import ModelClient

# Default router model id. The hosted router renamed nemotron3-nano →
# nemotron3-super (Nemotron-3-Super-120B-A12B: 120B/12B MoE, hybrid
# Mamba-Transformer, ~1M ctx). Confirmed against `GET /v1/models` 2026-06-29.
# Override via NOIR_MODEL without a code change if it moves again.
MODEL_ID = "nemotron3-super"


def _load_stub_script(path: str) -> list:
    """Read a JSON list of {"when": ..., "reply": {...}} entries.

    A missing file raises rather than falling back silently: a script that is
    ignored would produce screenshots of the wrong thing, which is worse than a
    crash."""
    import json
    from pathlib import Path

    from noir_agentic_demo.model_client.types import CompletionResponse

    raw = json.loads(Path(path).read_text())
    return [
        (e.get("when", ""), CompletionResponse.model_validate(e["reply"])) for e in raw
    ]


class RouterConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="NOIR_", env_file=".env", extra="ignore")

    base_url: str = "https://api.oppyai.com/v1"
    api_key: SecretStr = SecretStr("")
    model: str = MODEL_ID
    backend: Literal["router", "stub"] = "stub"
    deployment: Literal["hosted", "self"] = "hosted"
    # Path to a JSON list of scripted stub replies (NOIR_STUB_SCRIPT). Only read
    # when backend == "stub"; lets an offline run drive the loop down a chosen
    # path — e.g. requesting a search so the consent dialog and gate panel appear
    # for the documentation screenshots (scripts/capture_ui.py). Never consulted
    # against the real router, so it cannot affect a live session.
    stub_script: str = ""

    @property
    def router_host(self) -> str:
        return urlparse(self.base_url).hostname or ""

    def make_client(self) -> ModelClient:
        if self.backend == "stub":
            if self.stub_script:
                from noir_agentic_demo.model_client.scripted import ScriptedClient

                return ScriptedClient(_load_stub_script(self.stub_script))
            from noir_agentic_demo.model_client.stub import StubClient

            return StubClient()
        from noir_agentic_demo.model_client.client import RouterClient

        return RouterClient(self)
