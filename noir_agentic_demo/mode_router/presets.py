from __future__ import annotations

from pydantic import BaseModel

from noir_agentic_demo.loop.types import Mode
from noir_agentic_demo.model_client.types import (
    GENERAL_PRESET,
    REASONING_PRESET,
    SamplingPreset,
)


class ModePreset(BaseModel):
    enable_thinking: bool
    sampling: SamplingPreset
    max_tokens: int


PRESETS: dict[Mode, ModePreset] = {
    # Plain conversation: no thinking, no protocol — a quick friendly reply.
    "converse": ModePreset(
        enable_thinking=False, sampling=GENERAL_PRESET, max_tokens=512
    ),
    # Manual override: answer from the model's own knowledge, no tools/egress.
    "chat": ModePreset(
        enable_thinking=False, sampling=GENERAL_PRESET, max_tokens=1024
    ),
    # The default self-deciding agent and the manual "force search" override share
    # the tool-capable ReAct path and budget. The loop decision (search vs.
    # answer) needs far less room than a full reasoning dump; the summarizer keeps
    # its own budget. (Synthesis/answer text fits comfortably too.)
    "auto": ModePreset(
        enable_thinking=True, sampling=REASONING_PRESET, max_tokens=2048
    ),
    "search": ModePreset(
        enable_thinking=True, sampling=REASONING_PRESET, max_tokens=2048
    ),
}
