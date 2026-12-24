"""As-of builds read undated Bills, Members and Sponsors fields as they stood at the end of the
as-of day (D-66).

These files have no action date on their fields (chief patron, introduction date, member
chamber), so the event-date cut of an as-of build cannot reach them. Before D-66 an as-of build
read the newest version fetched, so a replay of day d could list bills, and their patrons, that
were first seen after d. The test replays real 2027 prefile days against the hourly versions in
bronze, so it needs a local warehouse and at least two 2027 versions; CI's empty bronze skips it.

The macro behind it is `undated_version_filter` in sql/macros/source_selection.sql. The training
warehouse (no as-of day) still reads the newest version; `scripts/table_digests.py` proved its
36 tables identical before and after the change.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import duckdb
import pytest

from ingest.build_warehouse import DB_PATH, WAREHOUSE_DIR, build_variant

TEST_DIR = WAREHOUSE_DIR / "_test"
BRONZE_DIR = WAREHOUSE_DIR / "bronze"
EASTERN = ZoneInfo("America/New_York")
BILLS_2027 = BRONZE_DIR / "bills" / "session_code=20271"


def versions(table: str) -> list[tuple[dt.datetime, int]]:
    """(fetch time, distinct bills) for each 2027 version of a bronze table, oldest first."""
    col = "bill_id" if table == "bills" else "bill_number"
    return duckdb.sql(
        f"SELECT fetched_at_utc, count(DISTINCT trim({col})) "
        f"FROM read_parquet('{BRONZE_DIR}/{table}/session_code=20271/*.parquet') "
        "GROUP BY 1 ORDER BY 1"
    ).fetchall()


def expected_version(table: str, day: dt.date) -> tuple[dt.datetime, int]:
    """The version an as-of build for `day` must read: the newest fetched before midnight
    Eastern at the end of `day`, or the oldest when none was fetched by then."""
    cutoff = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(), EASTERN)
    vs = versions(table)
    before = [v for v in vs if v[0] < cutoff]
    return before[-1] if before else vs[0]


@pytest.fixture(scope="module")
def replays() -> dict[str, duckdb.DuckDBPyConnection]:
    if not DB_PATH.exists() or not any(BILLS_2027.glob("*.parquet")):
        pytest.skip("no local warehouse or 2027 Bills.csv in bronze")
    if len(versions("bills")) < 2:
        pytest.skip("only one 2027 Bills.csv version in bronze: nothing to cap")
    TEST_DIR.mkdir(parents=True, exist_ok=True)
    cons = {}
    for day in DAYS:
        db = TEST_DIR / f"undated_{day}.duckdb"
        ok = build_variant(db, {"asof_date": day}, select="+dim_bill +fact_patron")
        assert ok, f"as-of build {day} failed, see {db.parent / (db.stem + '_dbt')}"
        cons[day] = duckdb.connect(str(db), read_only=True)
    yield cons
    for day, con in cons.items():
        con.close()
        (TEST_DIR / f"undated_{day}.duckdb").unlink(missing_ok=True)


# The first 2027 version was fetched 2026-12-17 19:44 ET; the next at 19:07 ET on Dec 18, which
# is already Dec 19 in UTC. So Dec 18 tests the Eastern end of day, and Dec 16 the fallback.
DAYS = ("2026-12-16", "2026-12-18", "2026-12-21")


@pytest.mark.slow
@pytest.mark.parametrize("day", DAYS)
def test_asof_build_lists_only_bills_fetched_by_the_end_of_the_day(replays, day):
    fetched, n_bills = expected_version("bills", dt.date.fromisoformat(day))
    got = (
        replays[day]
        .execute(
            "SELECT count(*), max(introduction_date) FROM dim_bill "
            "WHERE session_code = '20271' AND source = 'lis'"
        )
        .fetchall()[0]
    )
    assert got[0] == n_bills, f"as of {day}: {got[0]} bills, the {fetched} version has {n_bills}"
    # The newest version lists more bills than any capped day here, so the old rule fails.
    assert n_bills < versions("bills")[-1][1]


@pytest.mark.slow
@pytest.mark.parametrize("day", DAYS)
def test_asof_build_reads_patrons_from_the_same_version(replays, day):
    fetched, _ = expected_version("sponsors", dt.date.fromisoformat(day))
    want = duckdb.execute(
        "SELECT count(DISTINCT regexp_replace(trim(bill_number), '^([A-Z]{2})0*', '\\1')) "
        f"FROM read_parquet('{BRONZE_DIR}/sponsors/session_code=20271/*.parquet') "
        "WHERE fetched_at_utc = ?",
        [fetched],
    ).fetchall()[0][0]
    got = (
        replays[day]
        .execute(
            "SELECT count(DISTINCT bill_key) FROM fact_patron "
            "WHERE session_code = '20271' AND source = 'lis_sponsors'"
        )
        .fetchall()[0][0]
    )
    assert got == want


@pytest.mark.slow
def test_no_bill_in_an_asof_build_was_introduced_after_the_day(replays):
    """The filing facts of a bill first seen later cannot reach an earlier forecast day."""
    for day in DAYS[1:]:  # the fallback day reads the oldest version, which is later by design
        late = (
            replays[day]
            .execute(
                "SELECT count(*) FROM dim_bill WHERE session_code = '20271' "
                "AND introduction_date > CAST(? AS DATE)",
                [day],
            )
            .fetchall()[0][0]
        )
        assert late == 0, f"as of {day}: {late} bills introduced after the day"
