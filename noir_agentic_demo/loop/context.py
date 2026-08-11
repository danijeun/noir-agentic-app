"""Sliding context window over the shared model budget (R8.1):
estimate tokens cheaply, trim oldest non-system turns, keep a reserve so a
mid-episode call never blows the window. Budget is set by the caller
(LoopConfig.context_token_budget = 128K for Nemotron-3-Super; see §4)."""
from __future__ import annotations

from noir_agentic_demo.model_client.types import Message


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


class ContextWindow:
    def __init__(
        self, system_prompt: str, token_budget: int = 128_000, reserve: int = 0
    ) -> None:
        self._system = Message(role="system", content=system_prompt)
        self._turns: list[Message] = []
        # Messages exempt from trimming. A list, not a single slot: a turn can
        # pin BOTH the live task and the attached-document context it is about
        # (loop/controller.py), and a single slot silently let the earlier pin
        # be trimmed away. Identity-compared, so duplicate content is fine.
        self._pinned: list[Message] = []
        self._budget = token_budget
        # trim down to budget - reserve so remaining() never starts at zero
        self._trim_target = max(1, token_budget - reserve)

    def append(self, role: str, content: str, pin: bool = False) -> None:
        self.append_message(Message(role=role, content=content), pin)

    def append_message(self, msg: Message, pin: bool = False) -> None:
        """Append a fully-formed message (carrying native tool_calls or a tool
        result) so the native-tool path can replay the protocol turns."""
        self._turns.append(msg)
        if pin:
            self._pinned.append(msg)  # live task / its documents — never trimmed
        self._trim()

    def _trim(self) -> None:
        def total() -> int:
            return estimate_tokens(self._system.content) + sum(
                estimate_tokens(m.content) for m in self._turns
            )

        # drop oldest turns first, but keep the pinned task and the latest turn.
        # Never drop a native tool_call request or its tool result: orphaning
        # either half makes the router reject the next call (protocol violation).
        def droppable(m: Message) -> bool:
            return (
                not any(m is p for p in self._pinned)
                and not m.tool_calls
                and m.role != "tool"
            )

        while total() > self._trim_target and len(self._turns) > 2:
            for i, m in enumerate(self._turns[:-1]):
                if droppable(m):
                    del self._turns[i]
                    break
            else:
                break

    def messages(self) -> list[Message]:
        return [self._system, *self._turns]

    def remaining(self) -> int:
        used = estimate_tokens(self._system.content) + sum(
            estimate_tokens(m.content) for m in self._turns
        )
        return max(0, self._budget - used)
