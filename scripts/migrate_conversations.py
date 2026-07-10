"""One-time migration: claim pre-auth (flat) conversations for a specific user.

Before auth, conversations lived directly in `conversations_store/*.jsonl.enc`.
With per-user isolation each user's data lives under `<store>/<sub>/`. This
script moves the orphaned flat files into one user's `sub` partition.

Find your `sub`: enable auth, sign in, then `curl --cookie ... /api/auth/me`
(or read it from the browser devtools network tab). It's the stable Google user
id, e.g. `103547991597142817347`.

Usage:
    python scripts/migrate_conversations.py --sub <SUB>            # dry run
    python scripts/migrate_conversations.py --sub <SUB> --apply    # do it
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from noir_agentic_demo.runner import CONVERSATIONS_ROOT


def _flat_files(root: Path, pattern: str) -> list[Path]:
    """Top-level files only — never recurse into existing per-user subdirs."""
    return [p for p in root.glob(pattern) if p.is_file()]


def _plan(sub: str) -> list[tuple[Path, Path]]:
    moves: list[tuple[Path, Path]] = []
    for f in _flat_files(CONVERSATIONS_ROOT, "*.jsonl.enc"):
        moves.append((f, CONVERSATIONS_ROOT / sub / f.name))
    return moves


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sub", required=True, help="target Google user id (sub)")
    ap.add_argument("--apply", action="store_true", help="perform the move (default: dry run)")
    args = ap.parse_args()

    if "/" in args.sub or args.sub in {"", ".", ".."}:
        print(f"refusing suspicious --sub {args.sub!r}", file=sys.stderr)
        return 2

    moves = _plan(args.sub)
    if not moves:
        print("nothing to migrate — no flat (pre-auth) files found.")
        return 0

    for src, dst in moves:
        if dst.exists():
            print(f"SKIP  {src}  (target already exists: {dst})")
            continue
        print(f"{'MOVE' if args.apply else 'PLAN'}  {src}  ->  {dst}")
        if args.apply:
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)

    if not args.apply:
        print("\ndry run — re-run with --apply to perform the moves.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
