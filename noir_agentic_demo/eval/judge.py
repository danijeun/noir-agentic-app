"""Offline LLM-as-judge for the eval harness only. Rates how well an episode's
final answer completes the task (0-1), minus a small step-cost penalty. Not used
on the live request path — it costs one extra router call per episode and exists
purely to produce a quality metric in `eval/run.py`."""
from __future__ import annotations

import re

from noir_agentic_demo.loop.types import EpisodeResult
from noir_agentic_demo.model_client.types import CompletionRequest, Message, ModelClient

_JUDGE_PROMPT = """\
Task: {task}
Final answer given: {answer}

Rate how well the answer completes the task on a 0-100 scale.
Reply with ONLY the number."""


class EpisodeJudge:
    def __init__(self, client: ModelClient, step_penalty: float = 0.05):
        self._client = client
        self._step_penalty = step_penalty

    def score(self, task: str, result: EpisodeResult) -> float:
        resp = self._client.complete(
            CompletionRequest(
                messages=[
                    Message(
                        role="user",
                        content=_JUDGE_PROMPT.format(task=task[:1000], answer=result.answer[:2000]),
                    )
                ],
                max_tokens=8,
                enable_thinking=False,
            )
        )
        match = re.search(r"\d+", resp.content)
        completion = min(int(match.group(0)), 100) / 100 if match else 0.0
        return completion - self._step_penalty * len(result.steps)
