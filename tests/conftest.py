"""Shared fixtures.

`warehouse` opens the DuckDB file that `python -m ingest.build_warehouse` builds from the local
bronze archive. Raw LIS data is never committed (invariant 6), so a fresh clone or CI without the
private archive has no warehouse: those tests skip with a reason instead of failing.
"""

from pathlib import Path

import duckdb
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
WAREHOUSE_DB = REPO_ROOT / "data" / "warehouse" / "bill_odds.duckdb"


@pytest.fixture(scope="session")
def warehouse():
    if not WAREHOUSE_DB.exists():
        pytest.skip("no warehouse: run `uv run python -m ingest.build_warehouse` first")
    con = duckdb.connect(str(WAREHOUSE_DB), read_only=True)
    yield con
    con.close()
