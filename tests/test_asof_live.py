"""The as-of rule's Phase 5 additions: D-58 option B (Bills.csv sets the day before History is
regenerated) and the late floor session guard (D-50 open risk), with their refusals.

Every refusal must fall back to option A (hold): an AsOfError, never a guessed date.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import duckdb
import pytest

from model import asof

UTC = dt.UTC
H_SHA, B_SHA = "a" * 64, "b" * 64
STALE_HISTORY = {
    "file": "History",
    "sha256": H_SHA,
    "fetched_at_utc": "2026-12-22T14:00:00Z",
    "last_modified": "Thu, 30 Jul 2026 01:00:01 GMT",
}


def bills(lm: str | None, fetched: str = "2027-01-12T23:17:00Z", sha: str = B_SHA) -> dict:
    return {"file": "Bills", "sha256": sha, "fetched_at_utc": fetched, "last_modified": lm}


def setup(tmp_path: Path, *records: dict) -> dict:
    manifest = tmp_path / "manifest.jsonl"
    base = {"session_code": "20271", "status": 200}
    manifest.write_text("".join(json.dumps({**base, **r}) + "\n" for r in records))
    site = tmp_path / "site.yaml"
    site.write_text("publish:\n  history_day_complete_hour_et: 18\n  history_max_lag_days: 2\n")
    return {"manifest": manifest, "site_yaml": site, "history_sha": H_SHA, "bills_sha": B_SHA}


def at(y, m, d, h, mi=17) -> dt.datetime:
    return dt.datetime(y, m, d, h, mi, tzinfo=UTC)


# ---------------------------------------------------------------- option B
def test_option_b_lets_a_fresh_bills_file_set_the_day_and_says_so(tmp_path):
    kw = setup(tmp_path, STALE_HISTORY, bills("Tue, 12 Jan 2027 23:30:00 GMT"))  # 6:30 PM ET
    a = asof.resolve("20271", at(2027, 1, 13, 11), bills_only=True, **kw)
    assert (a.as_of, a.history_cover_date) == (dt.date(2027, 1, 12), dt.date(2026, 7, 29))
    assert a.source == "bills" and a.publishable and not a.override
    assert a.bills_last_modified_utc == "2027-01-12T23:30:00Z"


def test_without_option_b_a_stale_history_still_refuses(tmp_path):
    kw = setup(tmp_path, STALE_HISTORY, bills("Tue, 12 Jan 2027 23:30:00 GMT"))
    with pytest.raises(asof.AsOfError, match="history_max_lag_days"):
        asof.resolve("20271", at(2027, 1, 13, 11), **kw)


def test_option_b_ends_after_the_owners_cut_off(tmp_path):
    kw = setup(tmp_path, STALE_HISTORY, bills("Fri, 15 Jan 2027 23:30:00 GMT"))
    assert asof.resolve("20271", at(2027, 1, 16, 4, 59), bills_only=True, **kw).source == "bills"
    with pytest.raises(asof.AsOfError, match=r"option B \(D-58\) ended 2027-01-15"):
        asof.resolve("20271", at(2027, 1, 16, 5, 0), bills_only=True, **kw)  # midnight Eastern


def test_option_b_refuses_a_bills_file_without_last_modified(tmp_path):
    kw = setup(tmp_path, STALE_HISTORY, bills(None))
    with pytest.raises(asof.AsOfError, match="option B .* refused: .*no Last-Modified"):
        asof.resolve("20271", at(2027, 1, 13, 11), bills_only=True, **kw)


def test_option_b_refuses_a_stale_bills_file(tmp_path):
    kw = setup(tmp_path, STALE_HISTORY, bills("Fri, 08 Jan 2027 23:30:00 GMT"))
    with pytest.raises(asof.AsOfError, match="Bills.csv covers 2027-01-08 .* 5 days old"):
        asof.resolve("20271", at(2027, 1, 13, 11), bills_only=True, **kw)


def test_option_b_refuses_a_missing_bills_file(tmp_path):
    kw = setup(tmp_path, STALE_HISTORY)
    with pytest.raises(asof.AsOfError, match="no successful Bills.csv fetch"):
        asof.resolve("20271", at(2027, 1, 13, 11), bills_only=True, **kw)


def test_option_b_is_not_used_while_history_is_fresh(tmp_path):
    fresh = {**STALE_HISTORY, "last_modified": "Wed, 13 Jan 2027 02:00:00 GMT"}  # 9 PM Jan 12
    kw = setup(tmp_path, fresh, bills("Wed, 13 Jan 2027 15:00:00 GMT"))
    a = asof.resolve("20271", at(2027, 1, 13, 16), bills_only=True, **kw)
    assert a.source == "history" and a.as_of == dt.date(2027, 1, 12)


def test_the_real_launch_case_history_from_july_bills_from_tonight(tmp_path):
    """The state on 2026-12-23: History last written 2026-07-30, Bills.csv hourly."""
    kw = setup(tmp_path, STALE_HISTORY, bills("Thu, 24 Dec 2026 00:00:02 GMT"))
    a = asof.resolve("20271", at(2026, 12, 24, 2, 7), bills_only=True, **kw)
    assert a.as_of == dt.date(2026, 12, 23) and a.lag_days == 147


def _warehouse(open_in_history: bool) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE dim_bill AS SELECT * FROM (VALUES ('20271:HB1', '20271', 'HB1'), "
        "('20271:HB2', '20271', 'HB2')) t(bill_key, session_code, bill_number)"
    )
    con.execute(
        "CREATE TABLE label_bill_outcome AS SELECT * FROM (VALUES "
        "('20271:HB1', 'failed'), ('20271:HB2', 'open')) t(bill_key, terminal_class)"
    )
    listed = "('20271', 'HB1'), ('20271', 'HB2')" if open_in_history else "('20271', 'HB1')"
    con.execute(
        f"CREATE TABLE stg_lis_history AS SELECT * FROM (VALUES {listed}) "
        "t(session_code, bill_number)"
    )
    return con


def test_option_b_holds_when_history_lists_an_open_bill():
    asof.check_bills_only(_warehouse(open_in_history=False), "20271")  # a resolved carryover
    with pytest.raises(asof.AsOfError, match="lists 1 open bills"):
        asof.check_bills_only(_warehouse(open_in_history=True), "20271")


# ---------------------------------------------------------------- late floor sessions
CROSSOVER = dt.date(2027, 2, 9)  # estimated, config/session_calendar.yaml


def _history(lm: str) -> dict:
    return {**STALE_HISTORY, "last_modified": lm}


def test_late_floor_guard_moves_crossover_day_back_one_on_a_late_action(tmp_path):
    kw = setup(tmp_path, _history("Wed, 10 Feb 2027 02:00:00 GMT"), SETTLED_BILLS)  # 9 PM Feb 9
    calls = []

    def late(day, after):
        calls.append((day, after))
        return 3

    a = asof.resolve("20271", at(2027, 2, 10, 16), late=late, **kw)
    assert calls == [(CROSSOVER, dt.datetime(2027, 2, 10, 2, 0, tzinfo=UTC))]
    assert (a.as_of, a.history_cover_date, a.late_floor) == (CROSSOVER - dt.timedelta(1),) * 2 + (
        True,
    )


# Bills.csv regenerated at 10:00 AM Eastern the morning after crossover
SETTLED_BILLS = bills("Wed, 10 Feb 2027 15:00:00 GMT", fetched="2027-02-10T15:17:00Z")


def test_late_floor_guard_keeps_the_day_once_a_later_bills_file_shows_no_late_action(tmp_path):
    kw = setup(tmp_path, _history("Wed, 10 Feb 2027 02:00:00 GMT"), SETTLED_BILLS)
    a = asof.resolve("20271", at(2027, 2, 10, 16), late=lambda d, t: 0, **kw)
    assert a.as_of == CROSSOVER and not a.late_floor


def test_right_after_history_the_late_floor_day_waits_for_the_morning_bills_file(tmp_path):
    """The run just after History is written (9 PM) cannot see a floor action entered later,
    and LIS does not regenerate Bills overnight: the day stays the one before until a Bills
    version from 6 AM Eastern the next day or later is loaded (leakage audit 2026-12-23)."""
    evening = bills("Wed, 10 Feb 2027 01:00:00 GMT", fetched="2027-02-10T01:17:00Z")  # 8 PM
    kw = setup(tmp_path, _history("Wed, 10 Feb 2027 02:00:00 GMT"), evening)
    a = asof.resolve("20271", at(2027, 2, 10, 2, 17), late=lambda d, t: 0, **kw)
    assert a.as_of == CROSSOVER - dt.timedelta(1) and a.late_floor
    early = bills("Wed, 10 Feb 2027 10:00:00 GMT", fetched="2027-02-10T10:17:00Z")  # 5 AM ET
    kw = setup(tmp_path, _history("Wed, 10 Feb 2027 02:00:00 GMT"), early)
    assert asof.resolve("20271", at(2027, 2, 10, 10, 17), late=lambda d, t: 0, **kw).late_floor
    kw = setup(tmp_path, _history("Wed, 10 Feb 2027 02:00:00 GMT"))  # no Bills version at all
    assert asof.resolve("20271", at(2027, 2, 10, 16), late=lambda d, t: 0, **kw).late_floor


def test_a_settled_bills_file_with_a_late_action_still_moves_the_day_back(tmp_path):
    kw = setup(tmp_path, _history("Wed, 10 Feb 2027 02:00:00 GMT"), SETTLED_BILLS)
    a = asof.resolve("20271", at(2027, 2, 10, 16), late=lambda d, t: 2, **kw)
    assert a.as_of == CROSSOVER - dt.timedelta(1) and a.late_floor


def test_late_floor_guard_is_not_consulted_on_an_ordinary_day(tmp_path):
    kw = setup(tmp_path, _history("Wed, 03 Feb 2027 02:00:00 GMT"))

    def late(day, after):
        raise AssertionError("not a guard day")

    assert asof.resolve("20271", at(2027, 2, 3, 12), late=late, **kw).as_of == dt.date(2027, 2, 2)


def test_late_floor_days_are_crossover_and_the_end_of_the_session():
    days = asof.late_floor_days(asof.calendar_dates("20271"))
    eve = CROSSOVER - dt.timedelta(days=1)  # the crossover_eve checkpoint's day (D-67)
    assert days == {eve, CROSSOVER, *(dt.date(2027, 2, d) for d in (24, 25, 26, 27))}


def _bills_part(folder: Path, name: str, sha: str, fetched: str, rows: list[tuple]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    values = ", ".join(f"('{b}', DATE '{d}', '{t}')" for b, d, t in rows)
    duckdb.sql(
        f"COPY (SELECT bill_id, d AS last_house_action_date, t AS last_house_action, "
        "NULL::DATE AS last_senate_action_date, NULL::VARCHAR AS last_senate_action, "
        "NULL::DATE AS last_conference_action_date, NULL::VARCHAR AS last_conference_action, "
        "NULL::DATE AS last_governor_action_date, NULL::VARCHAR AS last_governor_action, "
        f"'{sha}' AS source_sha256, TIMESTAMPTZ '{fetched}' AS fetched_at_utc "
        f"FROM (VALUES {values}) v(bill_id, d, t)) TO '{folder / name}.parquet' (FORMAT parquet)"
    )


def test_late_actions_counts_actions_first_written_after_history(tmp_path):
    bronze = tmp_path / "bills"
    parts = bronze / "session_code=20271"
    day = "2027-02-09"
    # v1 written 8:45 PM (before History's 9 PM), v2 written 11:00 PM; v3 has no Last-Modified
    _bills_part(parts, "v1", "1" * 64, "2027-02-10 02:17:00+00", [("HB1", day, "Passed House")])
    _bills_part(
        parts,
        "v2",
        "2" * 64,
        "2027-02-10 04:17:00+00",
        [("HB1", day, "Passed House"), ("HB2", day, "Passed House")],
    )
    _bills_part(parts, "v3", "3" * 64, "2027-02-10 05:17:00+00", [("HB3", day, "Defeated")])
    manifest = tmp_path / "m.jsonl"
    recs = [
        bills("Wed, 10 Feb 2027 01:45:00 GMT", "2027-02-10T02:17:00Z", "1" * 64),
        bills("Wed, 10 Feb 2027 04:00:00 GMT", "2027-02-10T04:17:00Z", "2" * 64),
        bills(None, "2027-02-10T05:17:00Z", "3" * 64),
    ]
    manifest.write_text(
        "".join(json.dumps({"session_code": "20271", "status": 200, **r}) + "\n" for r in recs)
    )
    history_lm = dt.datetime(2027, 2, 10, 2, 0, tzinfo=UTC)
    n = asof.late_actions("20271", CROSSOVER, history_lm, manifest=manifest, bronze=bronze)
    assert n == 2  # HB2 (written 11 PM) and HB3 (fetch time, header missing); not HB1
    # The run record's list (D-66): the same two, with when each was first written.
    rows = asof.late_action_rows("20271", CROSSOVER, history_lm, manifest=manifest, bronze=bronze)
    assert [(r["bill_number"], r["action"], r["first_written_utc"]) for r in rows] == [
        ("HB2", "Passed House", "2027-02-10T04:00:00Z"),
        ("HB3", "Defeated", "2027-02-10T05:17:00Z"),
    ]


# ---------------------------------------------------------------- clock changes
@pytest.mark.parametrize(
    "lm, covers",
    [
        ("Tue, 12 Jan 2027 22:30:00 GMT", "2027-01-11"),  # 5:30 PM EST: not a whole day yet
        ("Tue, 12 Jan 2027 23:00:00 GMT", "2027-01-12"),  # 6:00 PM EST
        ("Wed, 07 Apr 2027 22:30:00 GMT", "2027-04-07"),  # 6:30 PM EDT (reconvened day)
        ("Wed, 07 Apr 2027 21:59:00 GMT", "2027-04-06"),  # 5:59 PM EDT
        ("Sun, 14 Mar 2027 22:00:00 GMT", "2027-03-14"),  # 6:00 PM on the spring-forward day
        ("Sun, 07 Nov 2027 23:00:00 GMT", "2027-11-07"),  # 6:00 PM after the fall-back
    ],
)
def test_the_6pm_rule_follows_eastern_time_across_clock_changes(lm, covers):
    from email.utils import parsedate_to_datetime

    assert asof.covered_date(parsedate_to_datetime(lm), 18) == dt.date.fromisoformat(covers)
