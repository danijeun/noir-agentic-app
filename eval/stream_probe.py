"""Phase-0 streaming probe against the LIVE router (docs/streaming-plan.md).

Times every answer-token delta as it leaves the loop's `on_token` sink, per
mode, to tell WHERE "the answer appears in one lump" forms:

* router burstiness → few, huge deltas with long gaps at the loop level;
* pipeline lump     → loop trickles here but the HTTP hop (curl -N) lumps;
* marker latency    → reasoning streams early, first answer token late
                      (inherent to the prompted ANSWER: path).

Counts/timings only are printed — never delta content (CLAUDE.md §2.4).

Usage: python -m eval.stream_probe [--case chat|auto-nosearch|auto-search|all]
"""
from __future__ import annotations

import argparse
import statistics
import time

from noir_agentic_demo.loop.types import ConsentDecision, ConsentRequest
from noir_agentic_demo.runner import Runner

CASES: dict[str, tuple[str | None, str]] = {
    # mode (None → let the runner classify), task
    "chat": ("chat", "Explain in about 150 words why the sky is blue."),
    "auto-nosearch": (None, "What is the capital of Australia? Answer in one short paragraph."),
    "auto-search": (None, "What are the latest news headlines about NVIDIA?"),
}


class Timeline:
    """Timestamps of every delta on one sink; content is never stored."""

    def __init__(self, t0: float) -> None:
        self._t0 = t0
        self.events: list[tuple[float, int]] = []  # (seconds since start, chars)

    def hit(self, text: str) -> None:
        self.events.append((time.monotonic() - self._t0, len(text)))

    def report(self, name: str) -> None:
        if not self.events:
            print(f"  {name:<10} (no deltas)")
            return
        times = [t for t, _ in self.events]
        sizes = [n for _, n in self.events]
        gaps = [b - a for a, b in zip(times, times[1:])]
        top = sorted(sizes, reverse=True)[:3]
        print(
            f"  {name:<10} first {times[0]:6.2f}s  last {times[-1]:6.2f}s  "
            f"deltas {len(sizes):4d}  chars {sum(sizes):5d}  "
            f"gap mean {statistics.mean(gaps) * 1000:6.0f}ms max "
            f"{max(gaps) * 1000:6.0f}ms  biggest deltas {top}"
            if gaps
            else f"  {name:<10} first {times[0]:6.2f}s  SINGLE delta of "
            f"{sizes[0]} chars — one lump"
        )


def run_case(runner: Runner, name: str, mode: str | None, task: str) -> None:
    print(f"\n== {name}: mode={mode or 'classified'} ==")
    t0 = time.monotonic()
    answer = Timeline(t0)
    reasoning = Timeline(t0)
    phases: list[tuple[float, str]] = []

    def on_consent(creq: ConsentRequest) -> ConsentDecision:
        return ConsentDecision(approved=True, query=creq.query, auto=True)

    rep = runner.run_episode(
        task,
        space=runner.space("stream-probe"),
        evaluate=False,
        mode=mode,
        on_token=lambda text: answer.hit(text),
        on_reasoning=lambda _step, text: reasoning.hit(text),
        on_phase=lambda _step, phase: phases.append((time.monotonic() - t0, phase)),
        on_consent=on_consent,
    )
    wall = time.monotonic() - t0
    print(f"  wall {wall:.2f}s  answer {len(rep.result.answer)} chars  "
          f"steps {len(rep.result.steps)}")
    if phases:
        print("  phases    " + "  ".join(f"{p}@{t:.2f}s" for t, p in phases))
    reasoning.report("reasoning")
    answer.report("answer")
    streamed = sum(n for _, n in answer.events)
    if streamed < len(rep.result.answer.strip()) * 0.9:
        print(
            f"  !! streamed {streamed} chars but final answer is "
            f"{len(rep.result.answer)} — part of the answer arrived ONLY in final"
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", default="all", choices=[*CASES, "all"])
    args = ap.parse_args()
    runner = Runner()
    for name, (mode, task) in CASES.items():
        if args.case in (name, "all"):
            run_case(runner, name, mode, task)


if __name__ == "__main__":
    main()
