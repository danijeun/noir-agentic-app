"""Live check: does the agentic loop stream its reasoning trace + phase markers
through the new on_reasoning / on_phase callbacks against the REAL router?

Prints phases as they fire and the reasoning as it streams (first chars per
step), so we can eyeball that the Thinking-panel feed works end to end. Not a
unit test — needs live keys."""
from __future__ import annotations

import sys

from noir_agentic_demo.loop.types import ConsentDecision, ConsentRequest
from noir_agentic_demo.runner import Runner


def main() -> None:
    runner = Runner()
    space = runner.space("live-thinking")

    def auto_consent(creq: ConsentRequest) -> ConsentDecision:
        print(f"\n  [consent] approving search: {creq.query!r}", flush=True)
        return ConsentDecision(approved=True, query=creq.query, auto=True)

    reasoning_chars: dict[int, int] = {}

    def on_phase(step: int, phase: str) -> None:
        print(f"\n  [phase] step {step} -> {phase}", flush=True)

    def on_reasoning(step: int, text: str) -> None:
        # Stream a live preview of the reasoning for this step.
        seen = reasoning_chars.get(step, 0)
        if seen == 0:
            print(f"\n  [reasoning step {step}] ", end="", flush=True)
        if seen < 400:
            sys.stdout.write(text)
            sys.stdout.flush()
        reasoning_chars[step] = seen + len(text)

    task = sys.argv[1] if len(sys.argv) > 1 else (
        "what was the result of Uruguay vs Cape Verde at the world cup"
    )
    print(f"=== TASK: {task!r}")
    rep = runner.run_episode(
        task, space=space, evaluate=False, on_consent=auto_consent,
        on_reasoning=on_reasoning, on_phase=on_phase,
    )
    print("\n\n--- SUMMARY ---")
    print(f"  MODE={rep.mode} STEPS={len(rep.result.steps)}")
    print(f"  reasoning chars per step: {reasoning_chars}")
    searched = any(t.tool_query for t in rep.result.traces)
    print(f"  SEARCHED={searched}")
    print(f"  ANSWER: {rep.result.answer[:300]}")


if __name__ == "__main__":
    main()
