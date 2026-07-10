"""Live check: does the self-deciding "auto" agent choose to search on a current
factual question it can't know from training? Runs against the real router +
Brave (auto-approving the consent gate). Prints mode, whether a search fired,
the gate decisions, and the final answer. Not a unit test — needs live keys."""
from __future__ import annotations

from noir_agentic_demo.loop.types import ConsentDecision, ConsentRequest
from noir_agentic_demo.runner import Runner


def main() -> None:
    runner = Runner()
    space = runner.space("live-check")

    def auto_consent(creq: ConsentRequest) -> ConsentDecision:
        print(f"  [consent] approving search: {creq.query!r}")
        return ConsentDecision(approved=True, query=creq.query, auto=True)

    tasks = [
        "tell me the result of Uruguay and Cape Verde at the world cup",
        "tell me the latest news in AI",  # was: refused in 1 step, no search
        "what was the result of saudi arabia and spain in the world cup",  # was: hallucinated
    ]
    for task in tasks:
        print(f"\n=== TASK: {task!r}")
        rep = runner.run_episode(
            task, space=space, evaluate=False, on_consent=auto_consent,
            # mode=None -> auto-classify -> the self-deciding agent
        )
        searched = any(t.tool_query for t in rep.result.traces)
        flag = "OK" if searched else "!! NO SEARCH"
        print(f"  MODE={rep.mode} STEPS={len(rep.result.steps)} SEARCHED={searched} [{flag}]")
        for t in rep.result.traces:
            if t.tool_query:
                print(f"    query: {t.tool_query!r}  ({len(t.sources)} sources)")
        print(f"  ANSWER: {rep.result.answer[:240]}")


if __name__ == "__main__":
    main()
