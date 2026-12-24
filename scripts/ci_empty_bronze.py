"""Write an empty bronze layer for CI, so the warehouse SQL builds and its assertions run
without any LIS data (invariant 6: raw data is never in the repo or on a CI runner without
the private archive).

    uv run python scripts/ci_empty_bronze.py [--out data/warehouse/bronze]

`ci/bronze_schema.json` holds each bronze table's column names and types (never a row). Every
table gets one zero-row Parquet file in a `session_code=00000` partition, the layout the dbt
sources read. The build then checks what an empty database can check: every model compiles and
runs, the column contracts hold, and every assertion runs. Assertions that need real rows
(golden outcomes, base rates, row counts) carry the dbt tag `needs_data` and are excluded in CI.

`--refresh` rewrites the schema file from the local bronze layer (run it after a bronze schema
change; the CI build fails until then, which is the point).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA = REPO_ROOT / "ci" / "bronze_schema.json"
BRONZE = REPO_ROOT / "data" / "warehouse" / "bronze"
PARTITION = "session_code=00000"


def refresh(bronze: Path = BRONZE, schema: Path = SCHEMA) -> dict[str, list[list[str]]]:
    out = {}
    for t in sorted(p.name for p in bronze.iterdir() if p.is_dir()):
        rows = duckdb.sql(
            f"DESCRIBE SELECT * FROM read_parquet('{bronze}/{t}/*/*.parquet', "
            "hive_partitioning=true, hive_types_autocast=false, union_by_name=true)"
        ).fetchall()
        out[t] = [[r[0], r[1]] for r in rows]
    schema.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    return out


def write_empty(out: Path = BRONZE, schema: Path = SCHEMA) -> int:
    """One zero-row Parquet file per table; refuses to write over a real bronze layer."""
    tables = json.loads(schema.read_text())
    for name in tables:
        part = out / name
        real = [p for p in part.glob("*/*.parquet") if p.parent.name != PARTITION]
        if real:
            raise SystemExit(f"{part} holds real bronze files; the empty layer is for CI only")
    for name, columns in tables.items():
        # session_code is the hive partition key, not a column of the file
        cols = [(c, t) for c, t in columns if c != "session_code"]
        select = ", ".join(f'CAST(NULL AS {t}) AS "{c}"' for c, t in cols)
        target = out / name / PARTITION / "empty.parquet"
        target.parent.mkdir(parents=True, exist_ok=True)
        duckdb.sql(f"COPY (SELECT {select} LIMIT 0) TO '{target}' (FORMAT parquet)")
    return len(tables)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=BRONZE)
    ap.add_argument("--refresh", action="store_true", help="rewrite ci/bronze_schema.json")
    args = ap.parse_args(argv)
    if args.refresh:
        print(f"refreshed {len(refresh())} tables in {SCHEMA}")
        return 0
    print(f"wrote {write_empty(args.out)} empty bronze tables under {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
