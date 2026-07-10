"""Tier-1 measurement: counts NOIR router round-trips per episode and cache
hits, against the LIVE router + Brave. Run with --no-cache to simulate the
pre-Tier-1 baseline (duplicate classify + no memoization).

Usage: python -m eval.tier1_measure [--no-cache] [--task "q"]
"""
from __future__ import annotations

import argparse
import time

from noir_agentic_demo.model_client.types import CompletionRequest, CompletionResponse
from noir_agentic_demo.runner import Runner

TASKS = [
    "who is the president of the us",          # regex-miss → time-sensitivity call + search
    "what is the capital of France",            # stable fact, no search
    "latest nvidia gpu release 2026",           # search-cue, search
]


class CountingClient:
    """Transparent wrapper that tallies router calls."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self.calls = 0

    def complete(self, req: CompletionRequest) -> CompletionResponse:
        self.calls += 1
        return self._inner.complete(req)

    def complete_stream(self, *a, **k):
        return self._inner.complete_stream(*a, **k)

    def health(self) -> bool:
        return self._inner.health()


def _bust_caches(runner: Runner) -> None:
    """Clear the Tier-1 caches before every episode → baseline behaviour."""
    runner.mode_router._ts_cache.clear()
    runner.search_tool.gates._cache.clear()
    runner.search_tool.gates.sensitivity._cache.clear()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-cache", action="store_true", help="bust caches each episode")
    ap.add_argument("--task", type=str, default="")
    args = ap.parse_args()

    runner = Runner()
    counter = CountingClient(runner.client)
    # Re-point every component at the counting client.
    runner.client = counter
    runner.controller._client = counter
    runner.mode_router._client = counter
    runner.search_tool._client = counter
    runner.search_tool.gates._client = counter
    runner.search_tool.gates.sensitivity._client = counter
    runner.search_tool._quarantine._client = counter

    tasks = [args.task] if args.task else TASKS
    total_calls = 0
    total_time = 0.0
    print(f"\nmode: {'NO-CACHE (baseline)' if args.no_cache else 'TIER-1 (cache on)'}\n")
    for task in tasks:
        if args.no_cache:
            _bust_caches(runner)
        counter.calls = 0
        t0 = time.monotonic()
        rep = runner.run_episode(task, evaluate=False, space=runner.space("measure"))
        dt = time.monotonic() - t0
        total_calls += counter.calls
        total_time += dt
        print(f"  router_calls={counter.calls:2d}  {dt:5.1f}s  [{rep.mode}]  {task}")
    ts = runner.mode_router._ts_cache
    print(f"\n  TOTAL router_calls={total_calls}  time={total_time:.1f}s")
    print(f"  ts_cache hits={ts.hits} misses={ts.misses}")


if __name__ == "__main__":
    main()
