"""The as-of rule's Phase 5 additions: D-58 option B (Bills.csv sets the day before History is
regenerated), with its refusals.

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
STALE_HISTORY = {"file": "History", "sha256": H_SHA, "fetched_at_utc": "2026-12-22T14:00:00Z",
                 "last_modified": "Thu, 30 Jul 2026 01:00:01 GMT"}  # fmt: skip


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
