"""Reviewed overlaps between action patterns (D-53).

The first pattern by `priority` classifies an action string, so where two matching patterns
disagree on event type, milestone or terminal class, the order is a decision. A pattern added or
moved to the wrong place can take rows from another without failing any coverage test ("Substitute
agreed to" once took 3,369 floor-passage rows, D-35). Each such combination is listed, with its
winner, in tests/fixtures/action_pattern_overlaps.csv, which the owner reviews; a combination
missing from that file, or with a different winner or different members, fails here.

Two sources of strings:
- the committed vocabulary (docs/recon/action_strings.csv), so CI checks without raw data;
- the local warehouse (every History string of every session), when it exists.

After an intentional change to the seed: run `uv run python scripts/gen_action_overlaps.py`,
review the diff, and commit the fixture with the seed.
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "recon"))

from action_vocab import (  # noqa: E402
    committed_strings,
    load_patterns,
    overlap_combinations,
    warehouse_strings,
)

FIXTURE = REPO_ROOT / "tests" / "fixtures" / "action_pattern_overlaps.csv"
COMPARED = ("winner_priority", "winner_outcome", "members", "differs_in")


def reviewed() -> dict[str, dict[str, str]]:
    with FIXTURE.open(newline="") as fh:
        return {r["priorities"]: r for r in csv.DictReader(fh)}


def problems(observed: dict[str, dict[str, str]], known: dict[str, dict[str, str]]) -> list[str]:
    """Combinations that are new, or whose winner or members changed, with an example each."""
    out = []
    for key, row in sorted(observed.items()):
        if key not in known:
            out.append(
                f"new overlap {key}: winner {row['winner_priority']} ({row['winner_outcome']}); "
                f"members {row['members']}; e.g. {row['example']!r}"
            )
            continue
        changed = [f for f in COMPARED if row[f] != known[key][f]]
        if changed:
            was = {f: known[key][f] for f in changed}
            now = {f: row[f] for f in changed}
            out.append(f"changed overlap {key}: was {was}, now {now}; e.g. {row['example']!r}")
    return out


def test_committed_vocabulary_has_only_reviewed_overlaps():
    """Runs everywhere, CI included: the committed strings need no raw LIS data."""
    observed = overlap_combinations(load_patterns(), committed_strings())
    found = problems(observed, reviewed())
    assert not found, "\n".join(found)


def test_warehouse_overlaps_match_the_reviewed_list_exactly(warehouse):
    """Every History string in the warehouse, plus the committed ones: the reviewed list must
    be complete and current, so a stale row (an overlap that no longer happens) fails too."""
    observed = overlap_combinations(
        load_patterns(), warehouse_strings(warehouse) + committed_strings()
    )
    known = reviewed()
    found = problems(observed, known)
    found += [
        f"stale overlap {k}: no string matches it now" for k in sorted(set(known) - set(observed))
    ]
    assert not found, "\n".join(found)


def test_a_moved_pattern_is_caught(monkeypatch):
    """The test can fail: give "Read third time" (650) a priority ahead of "passed" (630)."""
    patterns = load_patterns()
    for p in patterns:
        if p["priority"] == "650":
            p["priority"] = "625"
    patterns.sort(key=lambda p: int(p["priority"]))
    observed = overlap_combinations(patterns, committed_strings())
    found = problems(observed, reviewed())
    assert any("Read third time and passed" in f for f in found), found


@pytest.mark.parametrize("field", ["milestone", "terminal_class"])
def test_label_changing_overlaps_come_first_in_the_reviewed_list(field):
    rows = list(reviewed().values())
    changes = ["milestone" in r["differs_in"] or "terminal_class" in r["differs_in"] for r in rows]
    assert changes == sorted(changes, reverse=True)
    assert any(field in r["differs_in"] for r in rows)
