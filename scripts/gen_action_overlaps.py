"""Write the reviewed list of action-pattern overlaps (D-53).

    uv run python scripts/gen_action_overlaps.py

Patterns in sql/seeds/action_patterns.csv are tried in `priority` order and the first match
wins. Overlaps are normal, but where two matching patterns disagree on event type, milestone or
terminal class, the order decides the classification, and a badly placed pattern can quietly
take rows from another ("Substitute agreed to" once took 3,369 floor passages, D-35).

This script lists every such combination, from the local warehouse and the committed vocabulary,
into tests/fixtures/action_pattern_overlaps.csv. Milestone and terminal-class rows come first,
because they change labels. tests/test_action_overlaps.py fails on any combination missing from
the file or with a different winner. After an intentional change to the seed, run this, review
the diff row by row, and commit the file with the seed.
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import duckdb

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "recon"))

from action_vocab import (  # noqa: E402
    committed_strings,
    load_patterns,
    overlap_combinations,
    warehouse_strings,
)

FIXTURE = REPO_ROOT / "tests" / "fixtures" / "action_pattern_overlaps.csv"
DB_PATH = REPO_ROOT / "data" / "warehouse" / "bill_odds.duckdb"
COLUMNS = ("priorities", "winner_priority", "winner_outcome", "members", "differs_in", "example")


def ordered(rows: dict[str, dict[str, str]]) -> list[dict[str, str]]:
    """Label-changing overlaps first, then by the priorities, compared as numbers."""

    def key(r: dict[str, str]) -> tuple[int, list[int]]:
        changes_label = "milestone" in r["differs_in"] or "terminal_class" in r["differs_in"]
        return (0 if changes_label else 1, [int(x) for x in r["priorities"].split("|")])

    return sorted(rows.values(), key=key)


def main() -> int:
    patterns = load_patterns()
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        strings = warehouse_strings(con) + committed_strings()
    rows = ordered(overlap_combinations(patterns, strings))
    with FIXTURE.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {FIXTURE.relative_to(REPO_ROOT)}: {len(rows)} combinations")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
