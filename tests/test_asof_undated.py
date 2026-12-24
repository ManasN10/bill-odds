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


def expected_bills(day: dt.date) -> dict[str, tuple]:
    """bill -> (fetched_at_utc, title, introduction date, chief patron) of the version an as-of
    build for `day` must read for it: the newest fetched by the end of `day`, Eastern, that
    lists the bill, else the oldest that lists it (D-66, per bill since D-67)."""
    cutoff = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(), EASTERN)
    rows = duckdb.execute(
        "SELECT trim(bill_id), fetched_at_utc, trim(bill_description), introduction_date, "
        "trim(patron_name) "
        f"FROM read_parquet('{BRONZE_DIR}/bills/session_code=20271/*.parquet') ORDER BY 1, 2"
    ).fetchall()
    out: dict[str, tuple] = {}
    for bill, fetched, *fields in rows:
        if bill not in out or fetched < cutoff:  # rows are oldest first per bill
            out[bill] = (fetched, *fields)
    return out


@pytest.mark.slow
@pytest.mark.parametrize("day", DAYS)
def test_each_bill_reads_its_fields_from_its_version_as_of_the_day(replays, day):
    """Title, introduction date and chief patron of each 2027 bill come from the newest
    version fetched by the end of the day that lists it, else its first version."""
    want = {b: tuple(v[1:]) for b, v in expected_bills(dt.date.fromisoformat(day)).items()}
    got = {
        b: (t, i, p)
        for b, t, i, p in replays[day]
        .execute(
            "SELECT bill_number, title_current, introduction_date, chief_patron_name FROM dim_bill "
            "WHERE session_code = '20271' AND source = 'lis'"
        )
        .fetchall()
    }
    assert got == want


@pytest.mark.slow
def test_the_cap_reads_an_earlier_version_than_the_newest_for_some_bills(replays):
    """Not a vacuous test: on the capped days, some bills are read from a version older than
    the newest that lists them (the old, uncapped rule would read the newest)."""
    newest = {b: v[0] for b, v in expected_bills(dt.date(2099, 1, 1)).items()}
    older = sum(
        v[0] < newest[b]
        for day in DAYS[1:]
        for b, v in expected_bills(dt.date.fromisoformat(day)).items()
    )
    assert older > 0


@pytest.mark.slow
def test_the_live_build_passes_its_assertions_on_a_day_a_later_download_adds_bills():
    """The launch audit (D-67): with one Bills.csv version per session, a bill first downloaded
    after the day was missing from dim_bill while its summaries were not, and the live build
    (assertions on, as model/score_live.build_live_warehouse runs it) failed on Dec 18."""
    from model.score_live import FULL_HISTORY

    day = "2026-12-18"
    assert (
        len(versions("bills")) >= 2
        and versions("bills")[-1][1] > expected_version("bills", dt.date.fromisoformat(day))[1]
    )  # a later version does list more bills
    db = TEST_DIR / f"live_{day}.duckdb"
    try:
        ok = build_variant(db, {"asof_date": day, "history_cover_date": day}, with_tests=True,
                           exclude=FULL_HISTORY)  # fmt: skip
        assert ok, f"the live as-of build for {day} failed; see {db.parent / (db.stem + '_dbt')}"
    finally:
        db.unlink(missing_ok=True)


@pytest.mark.slow
@pytest.mark.parametrize("day", DAYS)
def test_asof_build_reads_patrons_from_each_bills_version(replays, day):
    """Sponsors rows per bill follow the bill's newest Sponsors version fetched by the end of
    the day, else its first. fact_patron drops some raw rows (a member listed twice, a role it
    does not map), so the check is relative to the training warehouse, which reads the newest
    version: a bill's count may differ from it only by the change in its raw rows."""
    cutoff = dt.datetime.combine(dt.date.fromisoformat(day) + dt.timedelta(days=1), dt.time(),
                                 EASTERN)  # fmt: skip
    rows = duckdb.execute(
        "SELECT regexp_replace(trim(bill_number), '^([A-Z]{2})0*', '\\1'), fetched_at_utc, "
        "count(*) "
        f"FROM read_parquet('{BRONZE_DIR}/sponsors/session_code=20271/*.parquet') "
        "GROUP BY 1, 2 ORDER BY 1, 2"
    ).fetchall()
    capped: dict[str, int] = {}
    newest: dict[str, int] = {}
    for bill, fetched, n in rows:  # oldest first per bill
        if bill not in capped or fetched < cutoff:
            capped[bill] = n
        newest[bill] = n
    sql = ("SELECT split_part(bill_key, ':', 2), count(*) FROM fact_patron "
           "WHERE session_code = '20271' AND source = 'lis_sponsors' GROUP BY 1")  # fmt: skip
    with duckdb.connect(str(DB_PATH), read_only=True) as train:
        full = dict(train.execute(sql).fetchall())
    got = dict(replays[day].execute(sql).fetchall())
    want = {b: full[b] + capped[b] - newest[b] for b in full}
    assert got == want
