"""Lenient extraction + strict validation of the model's step output (R3.1):
strip think-blocks, prefer ANSWER:, else first fenced json block, else first
balanced {...}. Pydantic validates; callers re-prompt once on failure."""
from __future__ import annotations

import re

from pydantic import ValidationError

from noir_agentic_demo.loop.types import AgentAction, ToolCall

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)

# The ANSWER: marker, tolerant of the markdown the model wraps around it. We
# tell the model to "use Markdown", so it routinely emits `**ANSWER:**`,
# `### ANSWER:`, or a quote/indent before it. The bare `^ANSWER:` match used to
# reject all of those, which sent a perfectly good answer into a reparse/continue
# spin (4 thinking steps, ~56K tokens) instead of terminating in one. Accept an
# optional heading/blockquote prefix, optional bold/italic emphasis, optional
# space before the colon, and optional closing emphasis after it.
_ANSWER_RE = re.compile(
    r"^[ \t]{0,3}(?:[#>]{1,6}[ \t]*)?(?:\*{1,2}|_{1,2})?[ \t]*"
    r"ANSWER[ \t]*:[ \t]*(?:\*{1,2}|_{1,2})?[ \t]*",
    re.MULTILINE,
)


class ParseFailure(ValueError):
    pass


def _first_balanced_object(text: str) -> str | None:
    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    return text[start : i + 1]
        start = text.find("{", start + 1)
    return None


def split_thinking(text: str) -> tuple[str, str]:
    """Return (joined think-block content, remaining visible text).

    Handles both `<think>...</think>` and the router's actual emission, where
    the chat template consumes the opening tag and the content arrives as
    `reasoning...</think>final answer`."""
    thinking = "\n\n".join(
        m.group(0)[len("<think>") : -len("</think>")].strip()
        for m in _THINK_RE.finditer(text)
    )
    text = _THINK_RE.sub("", text)
    if "</think>" in text and "<think>" not in text:
        head, _, tail = text.partition("</think>")
        thinking = f"{thinking}\n\n{head.strip()}".strip() if thinking else head.strip()
        text = tail
    return thinking, text.strip()


def _extract_answer(text: str) -> str | None:
    """A well-formed reply contains exactly one ANSWER:. Multiple occurrences
    mean untagged reasoning leaked into the visible text (the router sometimes
    drops the </think> close tag entirely) — in that degenerate case the real
    answer is the LAST ANSWER: line's own paragraph, not everything after the
    first match."""
    marks = list(_ANSWER_RE.finditer(text))
    if not marks:
        return None
    if len(marks) == 1:
        return text[marks[0].end() :].strip() or None
    tail = text[marks[-1].end() :]
    return tail.split("\n\n", 1)[0].strip() or None


def parse_action(text: str) -> AgentAction:
    _, text = split_thinking(text)

    answer = _extract_answer(text)
    if answer:
        return AgentAction(kind="answer", answer=answer)

    fenced = _FENCE_RE.search(text)
    candidate = fenced.group(1) if fenced else _first_balanced_object(text)
    if candidate:
        try:
            return AgentAction(kind="tool", tool_call=ToolCall.model_validate_json(candidate))
        except ValidationError as exc:
            raise ParseFailure(str(exc)) from exc

    raise ParseFailure("no ANSWER: line and no json tool block found")
