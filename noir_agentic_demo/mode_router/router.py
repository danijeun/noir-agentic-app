"""Mode classification, v3 (self-deciding). The old upfront chat-vs-search
classifier (regex cues + an LLM time-sensitivity check) was a HARD GATE: a wrong
guess locked the answer path out of search entirely, hallucinating
scores/prices/schedules. It is gone. Every real task now routes to "auto" — a
tool-capable ReAct agent that decides "do I reliably know this, or must I
search?" in-context (CLAUDE.md §3, prompts.SYSTEM_PROMPT). This router now only
splits off the chitchat fast-path ("converse"); the agent itself owns the
search decision. Manual "chat"/"search" overrides are honored upstream (runner).
"""
from __future__ import annotations

import re

from noir_agentic_demo.local_cache import BoundedCache
from noir_agentic_demo.loop.types import Mode
from noir_agentic_demo.model_client.types import (
    CLASSIFIER_PRESET,
    CompletionRequest,
    Message,
    ModelClient,
)

# Whole-message social turns: greetings, thanks, acknowledgements. Anchored to
# the end so a real question that merely starts with "ok"/"thanks" ("ok so when
# is the next game?") is NOT swallowed — only messages that are nothing but the
# pleasantry match. These carry no task, so they skip the ReAct protocol.
# Built from a repeatable alternation of pleasantry phrases + harmless fillers,
# so multi-token turns ("got it, thanks", "nice work man") still match while a
# turn carrying any real word ("ok so when is the next game?") does not.
_PLEASANTRY = (
    r"(?:hi|hey|hello|yo|sup|thanks?|thank you|thx|ty|cheers|"
    r"good (?:job|work|one|stuff|morning|afternoon|evening)|"
    r"nice|great|awesome|cool|sweet|wow|amazing|perfect|excellent|brilliant|"
    r"lol|lmao|haha+|ok|okay|kk?|got it|gotcha|sounds good|will do|makes sense|"
    r"np|no problem|my bad|sorry|bye|goodbye|see ya|see you|later|gn|good night|"
    r"work|job|much|a lot|so much|man|dude|buddy|friend|claude|again|"
    r"for (?:that|this|it|the help|helping)|and)"
)
_CONVERSE_TURN = re.compile(
    r"^[\s!.,'\"-]*" + _PLEASANTRY + r"(?:[\s!.,'\"-]+" + _PLEASANTRY + r")*[\s!.,'\"-]*$",
    re.IGNORECASE,
)

# Short turns the regex missed may still be social chitchat in another language
# ("como fue tu dia") or open small talk ("how was your day") that carries no
# task or question. One cheap, no-egress router call (gated to short inputs)
# catches these so they take the warm converse path instead of the ReAct loop.
_CHITCHAT_MAX_LEN = 80
_CHITCHAT_PROMPT = """\
Is this message PURELY social small talk — a greeting, thanks, an \
acknowledgement, or casual chitchat about the assistant itself — in ANY \
language?

Answer "yes" ONLY for messages that ask for NOTHING: bare greetings, thanks, \
acknowledgements, or questions about the assistant's day/feelings.

Answer "no" for ANYTHING that requests information, a result, a fact, an \
opinion, or an action — EVEN IF phrased casually ("tell me...", "give me...", \
"can you..."). When unsure, answer "no". A request to "tell me" or "give me" \
anything is NEVER small talk.

Examples:
"holaa" -> yes
"como fue tu dia" -> yes
"how was your day" -> yes
"thanks for the help" -> yes
"tell me the result of the game" -> no
"tell me about Uruguay" -> no
"how do I sort a list in python" -> no
"what is 2+2?" -> no
"what is the capital of France?" -> no
"summarize this for me" -> no

Message: {task}
Reply with ONLY yes or no."""


class ModeRouter:
    def __init__(self, client: ModelClient | None = None) -> None:
        # optional: enables the cheap chitchat LLM check for short turns the
        # regex misses ("como fue tu dia"). The agent owns the search decision,
        # so there is no time-sensitivity classifier here anymore.
        self._client = client
        self._chitchat_cache: BoundedCache[str, bool] = BoundedCache()

    def classify(self, task: str) -> Mode:
        # Pleasantries first: a bare "good job" / "thanks" must NOT be dragged
        # through the ReAct loop (which forced the empty-answer/reparse spin).
        if len(task) <= 40 and _CONVERSE_TURN.match(task):
            return "converse"
        # Short turn the regex missed: it may be non-English / open small talk
        # ("como fue tu dia"). One gated LLM check routes genuine chitchat to the
        # warm converse path; the length gate keeps this off the common task path.
        if (
            self._client is not None
            and len(task) <= _CHITCHAT_MAX_LEN
            and self._is_chitchat(task)
        ):
            return "converse"
        # Everything else is a real task: the self-deciding agent settles
        # know-vs-search in-context. No upfront search/chat split anymore.
        return "auto"

    def _is_chitchat(self, task: str) -> bool:
        return self._chitchat_cache.get_or_compute(
            task, lambda: self._yes_no_call(_CHITCHAT_PROMPT.format(task=task))
        )

    def _yes_no_call(self, prompt: str) -> bool:
        resp = self._client.complete(
            CompletionRequest(
                messages=[Message(role="user", content=prompt)],
                max_tokens=4,
                enable_thinking=False,
                sampling=CLASSIFIER_PRESET,  # low-variance: a 1-token decision
            )
        )
        return resp.content.strip().lower().startswith("yes")
