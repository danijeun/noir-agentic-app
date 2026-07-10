"""Search-quality eval against the LIVE router + Brave (not CI — costs calls).

Measures, per query and separately (so "search failed" is distinguishable from
"model failed"):
  - routing:   did the episode search when it should (and not when it shouldn't)?
  - retrieval: did the expected fact reach the summarizer's input at all?
  - answer:    does the final answer contain an acceptable fact?

Usage:  python -m eval.search_eval [--limit N] [--task "single question"]
Output: one line per case + a summary; content stays on this host.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

from noir_agentic_demo.runner import Runner

DATA = Path(__file__).with_name("search_eval_data.json")


def _any(patterns: list[str], text: str) -> bool:
    return any(re.search(p, text) for p in patterns)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--task", type=str, default="")
    args = ap.parse_args()

    cases = json.loads(DATA.read_text())
    if args.task:
        cases = [c for c in cases if args.task.lower() in c["task"].lower()]
    if args.limit:
        cases = cases[: args.limit]

    runner = Runner()
    space = runner.space("eval")
    quarantine = runner.search_tool._quarantine
    rows = []
    for case in cases:
        quarantine.contents.clear()
        t0 = time.monotonic()
        try:
            rep = runner.run_episode(case["task"], evaluate=False, space=space)
        except Exception as exc:  # keep the run going; report the failure
            rows.append((case["task"], "ERROR", str(exc)[:80]))
            continue
        dt = time.monotonic() - t0
        searched = any(t.tool_query for t in rep.result.traces)
        retrieved = "\n".join(quarantine.contents)
        routing_ok = searched == case["expect_search"]
        retrieval_ok = (
            _any(case["retrieval_any"], retrieved)
            if case.get("retrieval_any") and searched
            else None
        )
        answer_ok = _any(case["answer_any"], rep.result.answer)
        rows.append((
            case["task"],
            f"routing={'PASS' if routing_ok else 'FAIL'} "
            f"retrieval={'PASS' if retrieval_ok else 'FAIL' if retrieval_ok is False else 'n/a '} "
            f"answer={'PASS' if answer_ok else 'FAIL'}",
            f"{dt:.0f}s, {len(rep.result.steps)} step(s)",
        ))

    print()
    for task, verdict, extra in rows:
        print(f"{verdict}  [{extra}]  {task}")
    for metric in ("routing", "retrieval", "answer"):
        scored = [r for r in rows if f"{metric}=PASS" in r[1] or f"{metric}=FAIL" in r[1]]
        passed = sum(1 for r in scored if f"{metric}=PASS" in r[1])
        if scored:
            print(f"{metric}: {passed}/{len(scored)}")


if __name__ == "__main__":
    main()
