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


class RouterConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="NOIR_", env_file=".env", extra="ignore")

    base_url: str = "https://api.oppyai.com/v1"
    api_key: SecretStr = SecretStr("")
    model: str = MODEL_ID
    backend: Literal["router", "stub"] = "stub"
    deployment: Literal["hosted", "self"] = "hosted"

    @property
    def router_host(self) -> str:
        return urlparse(self.base_url).hostname or ""

    def make_client(self) -> ModelClient:
        if self.backend == "stub":
            from noir_agentic_demo.model_client.stub import StubClient

            return StubClient()
        from noir_agentic_demo.model_client.client import RouterClient

        return RouterClient(self)
