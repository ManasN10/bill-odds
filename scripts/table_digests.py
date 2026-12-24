"""Row count and content digest of every table in a DuckDB warehouse.

    uv run python scripts/table_digests.py [--db data/warehouse/bill_odds.duckdb] > digests.json
    uv run python scripts/table_digests.py --compare before.json after.json

Used to prove that a change to the SQL leaves the training warehouse unchanged (D-66): build,
save the digests, change the code, build again, compare. The digest does not depend on row
order: each row is cast to text and hashed, the row hashes are sorted, and the sorted list is
hashed again. Two tables with the same digest hold the same rows, duplicates included.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import duckdb

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = REPO_ROOT / "data" / "warehouse" / "bill_odds.duckdb"


def table_digests(db_path: Path) -> dict[str, dict]:
    """{table: {"rows": n, "md5": digest}} for every base table and view in the main schema."""
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        names = [
            r[0]
            for r in con.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'main' ORDER BY table_name"
            ).fetchall()
        ]
        out = {}
        for name in names:
            rows, md5 = con.execute(
                f"SELECT count(*), md5(coalesce(string_agg(h, '' ORDER BY h), '')) "
                f'FROM (SELECT md5(CAST(t AS VARCHAR)) AS h FROM "{name}" AS t)'
            ).fetchone()
            out[name] = {"rows": rows, "md5": md5}
        return out
    finally:
        con.close()


def compare(before: dict, after: dict) -> list[str]:
    """Human-readable differences; an empty list means the two warehouses match."""
    diffs = [f"only before: {t}" for t in sorted(before.keys() - after.keys())]
    diffs += [f"only after: {t}" for t in sorted(after.keys() - before.keys())]
    for t in sorted(before.keys() & after.keys()):
        if before[t] != after[t]:
            diffs.append(f"{t}: {before[t]} -> {after[t]}")
    return diffs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--compare", nargs=2, type=Path, metavar=("BEFORE", "AFTER"))
    args = ap.parse_args(argv)
    if args.compare:
        a, b = (json.loads(p.read_text()) for p in args.compare)
        diffs = compare(a, b)
        print("\n".join(diffs) if diffs else f"identical: {len(a)} tables")
        return 1 if diffs else 0
    json.dump(table_digests(args.db), sys.stdout, indent=1, sort_keys=True)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
