from __future__ import annotations

from noir_agentic_demo.quarantine.quarantine import (
    MAX_SUMMARY_LINES,
    dedupe_lines,
)


def test_dedupe_collapses_near_identical_lines():
    # the live failure mode: the summarizer restates one fact a dozen ways
    text = "\n".join(
        [
            "nba.com: The Knicks won the 2026 NBA championship over the Spurs.",
            "nba.com: The Knicks' championship was their first since 1973.",
            "nba.com: The Knicks won the 2026 NBA championship over the Spurs.",
            "nba.com: The Knicks won the 2026 championship beating the Spurs.",
            "nba.com: The Knicks championship over the Spurs in 2026.",
        ]
    )
    out = dedupe_lines(text).splitlines()
    # the three near-identical restatements collapse to one; the distinct
    # "first since 1973" fact survives
    assert len(out) == 2
    assert any("1973" in line for line in out)


def test_dedupe_caps_total_lines_but_keeps_missing():
    words = (
        "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo "
        "lima mike november oscar papa quebec romeo sierra tango"
    ).split()
    distinct = "\n".join(f"src.com: {w} {w}stuff unique{i}" for i, w in enumerate(words))
    text = distinct + "\nMISSING: the exact final score"
    out = dedupe_lines(text).splitlines()
    facts = [l for l in out if not l.startswith("MISSING:")]
    assert len(facts) == MAX_SUMMARY_LINES
    assert out[-1].startswith("MISSING:")  # control line always preserved


def test_dedupe_noop_on_already_distinct_short_summary():
    text = "a.com: fact one apple\nb.com: fact two banana\nc.com: fact three cherry"
    assert dedupe_lines(text) == text
