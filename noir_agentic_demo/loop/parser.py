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
# `**ANSWER**:`, `### ANSWER:`, or a quote/indent before it. The bare `^ANSWER:`
# match used to reject all of those, which sent a perfectly good answer into a
# reparse/continue spin (4 thinking steps, ~56K tokens) instead of terminating
# in one. Accept an optional heading/blockquote prefix, optional bold/italic
# emphasis (closing either before or after the colon), and optional space
# around the colon.
#
# The closing emphasis is a BACKREFERENCE to the opening one: it is only
# decoration when it mirrors an opener (`**ANSWER:**`). An unconditional
# `(?:\*{1,2})?` used to eat the opening `**`/`_` of an answer that legitimately
# STARTS with emphasis (`ANSWER: **Paris** is ...` → `Paris** is ...`), breaking
# the rendered Markdown. The `[*_]{1,2}(?=\s|$)` alternative only fires when the
# stars are followed by whitespace/end — that can never open a CommonMark
# emphasis span, so it is safe to treat as stray decoration (and it keeps the
# streaming answer-sink from emitting a half-arrived `**` closer as content).
_ANSWER_RE = re.compile(
    r"^[ \t]{0,3}(?:[#>]{1,6}[ \t]*)?(\*{1,2}|_{1,2})?[ \t]*"
    r"ANSWER[ \t]*(?:\1[ \t]*)?:[ \t]*(?:\1|[*_]{1,2}(?=\s|$))?[ \t]*",
    re.MULTILINE,
)

# Fenced blocks / inline code inside the visible text: an `ANSWER:` line quoted
# INSIDE a code sample (e.g. an answer explaining this very protocol) is content,
# not a marker. An unterminated fence (still streaming in) masks to end-of-text.
_CODE_SEGMENT_RE = re.compile(r"```[\s\S]*?(?:```|$)|`[^`\n]*`")


# Longest plausible marker with all its decoration (`   ### **ANSWER** : **`).
# Past this many characters, accumulated text can no longer BE a marker.
_MARKER_MAX_LEN = 24
_MARKER_DECORATION_RE = re.compile(r"[ \t#>*_]")


class ParseFailure(ValueError):
    pass


def strip_answer_prefix(text: str) -> str:
    """Drop a LEADING `ANSWER:` marker from text that is already the answer.

    The non-ReAct paths (synthesis, converse) get the whole model output as the
    answer, so there is no marker to find — but the model still copies one from
    context (the ReAct system prompt few-shots and the tool observations both
    spell `ANSWER:` out, so a post-search synthesis sees the token 7 times, and a
    single "No ANSWER: prefix" instruction loses to that). Strip only at the
    START: an `ANSWER:` occurring mid-answer is content, and `_extract_answer`'s
    "take everything after the marker" would truncate it."""
    lead = text.lstrip()
    m = _ANSWER_RE.match(lead)
    return lead[m.end() :].lstrip() if m else text


def answer_prefix_pending(text: str) -> bool:
    """True while `text` could still be growing INTO a leading marker.

    Only used by the streaming sink. Without it, the partial delta `"ANS"` looks
    marker-free and gets emitted, and then the completed `"ANSWER: hi"` strips to
    a SHORTER string than was already emitted — which the sink's monotonic
    len-check turns into a silently truncated answer. Holding back the first few
    characters until the question is settled costs one delta and never loses
    text: emission still starts from index 0."""
    if len(text) > _MARKER_MAX_LEN or _ANSWER_RE.match(text):
        return False
    skeleton = _MARKER_DECORATION_RE.sub("", text)[:7]
    return bool(skeleton) and "ANSWER:".startswith(skeleton)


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
    first match. Marker matches inside code fences / inline code are quoted
    content, never markers."""
    code_spans = [m.span() for m in _CODE_SEGMENT_RE.finditer(text)]
    marks = [
        m
        for m in _ANSWER_RE.finditer(text)
        if not any(s <= m.start() < e for s, e in code_spans)
    ]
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
