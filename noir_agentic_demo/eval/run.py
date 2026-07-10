"""Eval CLI: python -m noir_agentic_demo.eval.run --backend stub|router [--episodes N]
Runs the pilot tasks and prints per-episode metrics plus aggregates. `return` is
the offline LLM-judge quality score (one extra router call per episode); the
other fields are counts/timings only."""
from __future__ import annotations

import argparse

from noir_agentic_demo.eval.tasks import TASKS
from noir_agentic_demo.router_cfg.config import RouterConfig
from noir_agentic_demo.runner import Runner


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", choices=["stub", "router"], default=None)
    parser.add_argument("--episodes", type=int, default=1, help="passes over the task set")
    args = parser.parse_args()

    cfg = RouterConfig(backend=args.backend) if args.backend else RouterConfig()
    runner = Runner(cfg)
    space = runner.space("eval")
    print(f"backend={runner.cfg.backend} deployment={runner.cfg.deployment}")

    totals = {"episodes": 0, "steps": 0, "router_calls": 0, "tokens": 0,
              "parse_retries": 0, "gates_denied": 0, "return_sum": 0.0}

    for _ in range(args.episodes):
        for t in TASKS:
            report = runner.run_episode(t["task"], space=space)
            steps = report.result.steps
            denied = sum(1 for d in report.gate_decisions if not d["allowed"])
            totals["episodes"] += 1
            totals["steps"] += len(steps)
            totals["router_calls"] += sum(s.router_calls for s in steps)
            totals["tokens"] += sum(s.usage.total_tokens for s in steps)
            totals["parse_retries"] += sum(s.parse_retries for s in steps)
            totals["gates_denied"] += denied
            totals["return_sum"] += report.return_ or 0.0
            print(f"[{t['id']}] mode={report.mode} steps={len(steps)} "
                  f"return={report.return_:.2f} denied_gates={denied} "
                  f"dur={report.duration_s:.1f}s")

    n = totals["episodes"] or 1
    print(f"\n== aggregate ==\nepisodes={totals['episodes']} "
          f"avg_steps={totals['steps']/n:.1f} avg_return={totals['return_sum']/n:.2f} "
          f"router_calls={totals['router_calls']} tokens={totals['tokens']} "
          f"parse_retries={totals['parse_retries']} gates_denied={totals['gates_denied']}")


if __name__ == "__main__":
    main()
