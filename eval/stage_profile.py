"""Per-stage wall-time profiler against the LIVE router + Brave.

Attributes every router round-trip and Brave call to the pipeline stage that
issued it (classify / gate / react_step / quarantine / expansion / synthesize),
so we can see where an episode's seconds actually go and what to optimize.

Usage: python -m eval.stage_profile [--task "q"] [--runs N]
"""
from __future__ import annotations

import argparse
import threading
import time
from collections import defaultdict

from noir_agentic_demo.runner import Runner

TASKS = [
    "what is the capital of France",                 # chat — no search
    "who won the spain vs saudi arabia world cup match",  # search
    "latest nvidia gpu release 2026",                # search
]

_cur = threading.local()


def _label() -> str:
    return getattr(_cur, "label", "react_step")


class Acc:
    """Per-stage accumulators: router time/count, brave time/count."""

    def __init__(self) -> None:
        self.rt: dict[str, float] = defaultdict(float)   # router seconds
        self.rc: dict[str, int] = defaultdict(int)       # router calls
        self.bt: float = 0.0                              # brave seconds
        self.bc: int = 0                                 # brave calls
        self.local: float = 0.0                          # non-IO remainder

    def reset(self) -> None:
        self.rt.clear(); self.rc.clear(); self.bt = 0.0; self.bc = 0


def _staged(fn, label: str):
    """Wrap a stage method so router calls inside it are attributed to `label`."""

    def wrapper(*a, **k):
        prev = getattr(_cur, "label", None)
        _cur.label = label
        try:
            return fn(*a, **k)
        finally:
            _cur.label = prev if prev is not None else "react_step"

    return wrapper


def instrument(runner: Runner, acc: Acc) -> None:
    client = runner.client

    _complete = client.complete
    def complete(req):  # noqa: ANN001
        t0 = time.monotonic()
        try:
            return _complete(req)
        finally:
            acc.rt[_label()] += time.monotonic() - t0
            acc.rc[_label()] += 1
    client.complete = complete  # type: ignore[assignment]

    _stream = client.complete_streaming
    def complete_streaming(req, on_token):  # noqa: ANN001
        t0 = time.monotonic()
        try:
            return _stream(req, on_token)
        finally:
            acc.rt[_label()] += time.monotonic() - t0
            acc.rc[_label()] += 1
    client.complete_streaming = complete_streaming  # type: ignore[assignment]

    brave = runner.search_tool._brave
    _search = brave.search
    def search(query, count=5):  # noqa: ANN001
        t0 = time.monotonic()
        try:
            return _search(query, count=count)
        finally:
            acc.bt += time.monotonic() - t0
            acc.bc += 1
    brave.search = search  # type: ignore[assignment]

    # Stage labels around the methods that issue the calls.
    runner.mode_router.classify = _staged(runner.mode_router.classify, "classify")
    runner.search_tool.gates.run = _staged(runner.search_tool.gates.run, "gate")
    runner.search_tool._quarantine.summarize = _staged(
        runner.search_tool._quarantine.summarize, "quarantine")
    runner.search_tool._expanded_results = _staged(
        runner.search_tool._expanded_results, "expansion")
    runner.controller._synthesize = _staged(
        runner.controller._synthesize, "synthesize")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", type=str, default="")
    ap.add_argument("--runs", type=int, default=1)
    args = ap.parse_args()

    runner = Runner()
    acc = Acc()
    instrument(runner, acc)
    space = runner.space("profile")

    tasks = [args.task] if args.task else TASKS
    print(f"\nLIVE per-stage profile · host={runner.cfg.router_host}\n")
    for task in tasks:
        for _ in range(args.runs):
            acc.reset()
            t0 = time.monotonic()
            rep = runner.run_episode(task, evaluate=False, space=space)
            wall = time.monotonic() - t0
            router_total = sum(acc.rt.values())
            io = router_total + acc.bt
            print(f"── [{rep.mode}] {task!r}  wall={wall:.2f}s")
            print(f"     router total: {router_total:.2f}s "
                  f"({sum(acc.rc.values())} calls) · brave: {acc.bt:.2f}s "
                  f"({acc.bc}) · local: {wall - io:.2f}s")
            for stage in ("classify", "gate", "react_step", "quarantine",
                          "expansion", "synthesize"):
                if acc.rc.get(stage):
                    print(f"       {stage:11s} {acc.rt[stage]:5.2f}s  "
                          f"({acc.rc[stage]} call{'s' if acc.rc[stage] > 1 else ''})")
            print()


if __name__ == "__main__":
    main()
