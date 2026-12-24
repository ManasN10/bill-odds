"""The D-58 check (owner, D-61): option B forecasts rebuilt from History once it lists the bills.

Tested on fixtures, not on a replay of real days: no day yet has both an option B snapshot and a
History that lists its bills (2027's History still dates from July 2026 and lists only the
carryovers, which are never forecast), and replaying 2026 is not allowed before or after its
one-time test. The fixtures are a small audit log, two Bills.csv versions in bronze form and a
History-built warehouse with the referral the hourly file missed.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path

import duckdb
import polars as pl
import pytest

from model import history_compare as hc
from pipeline import audit

UTC = dt.UTC
DAY = dt.date(2027, 1, 12)
META = {
    "model_version": "v1.0.0",
    "session_code": "20271",
    "as_of": "2027-01-12",
    "as_of_rule": {"source": "bills"},
}


def row(n, p, stage=0):
    return {
        "bill_key": f"20271:HB{n}",
        "status": "open",
        "current_stage": stage,
        "p_law": p,
        "p1": 0.5,
        "p2": None,
        "p3": None,
        "p4": None,
    }


def tree_hash(d: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(d.rglob("*")):
        if f.is_file():
            h.update(str(f.relative_to(d)).encode() + f.read_bytes())
    return h.hexdigest()


@pytest.fixture
def audit_dir(tmp_path):
    d = tmp_path / "audit"
    early = dt.datetime(2027, 1, 13, 3, 17, tzinfo=UTC)
    history_day = META | {"as_of": "2027-01-11", "as_of_rule": {"source": "history"}}
    audit.write(d, [row(1, 0.4)], history_day, early - dt.timedelta(days=1))
    audit.write(d, [row(1, 0.30), row(2, 0.50), row(3, 0.20)], META, early)
    # a later run the same day replaces it: the comparison takes each day's last snapshot
    audit.write(d, [row(1, 0.31), row(2, 0.50), row(3, 0.20)], META, early + dt.timedelta(hours=2))
    return d


def test_option_b_days_take_each_days_last_snapshot_and_skip_history_days(audit_dir):
    days = hc.option_b_days(audit_dir)
    assert list(days) == [DAY]
    assert hc.published(audit_dir, days[DAY])["20271:HB1"] == {"p_law": 0.31, "stage": 0}


def test_compare_reports_median_p95_max_and_explains_only_large_moves():
    pub = {f"b{i}": {"p_law": 0.5, "stage": 0} for i in range(20)}
    rebuilt = {k: {"p_law": 0.5 + (0.01 if i < 18 else 0.0), "stage": 0} for i, k in enumerate(pub)}
    rebuilt["b19"] = {"p_law": 0.2, "stage": 0}  # a 30-point move
    asked = []
    out = hc.compare(pub, rebuilt, lambda k, p, r: asked.append(k) or ["why"], 0.10)
    s = out["stats"]
    assert s["n_compared"] == 20 and s["n_large"] == 1 and asked == ["b19"]
    assert s["median_abs_move"] == pytest.approx(0.01) and s["max_abs_move"] == pytest.approx(0.3)
    assert s["p95_abs_move"] == pytest.approx(0.01)  # nearest rank: the 19th of 20
    assert out["rows"][0]["bill_key"] == "b19" and out["rows"][0]["reasons"] == ["why"]


def test_reasons_name_the_missing_referral_and_a_stage_change():
    hist = {
        ("2026-12-10", "prefiled and ordered printed"),
        ("2026-12-10", "referred to committee on courts of justice"),
    }
    bills = {
        ("2026-12-10", "prefiled and ordered printed"),
        ("2026-12-10", "committee referral pending"),
    }
    why = hc.reasons(hist, bills, 0, 0)
    assert why == [
        "History has 'referred to committee on courts of justice' on 2026-12-10, "
        "which the hourly file never showed",
        "the hourly file showed 'committee referral pending' on 2026-12-10, which "
        "History does not have",
    ]
    assert hc.reasons(hist, hist, 0, 1)[0] == "stage 0 under option B, 1 from History"
    assert "no difference" in hc.reasons(hist, hist, 0, 0)[0]


def bronze_bills(tmp_path) -> Path:
    base = tmp_path / "bronze"
    part = base / "session_code=20271"
    part.mkdir(parents=True)
    rows = []
    for sha, fetched, text, d in [
        ("v1", dt.datetime(2027, 1, 12, 15), "Committee Referral Pending", dt.date(2026, 12, 10)),
        (
            "v2",
            dt.datetime(2027, 1, 13, 15),
            "Referred to Committee on Courts of Justice",
            dt.date(2027, 1, 13),
        ),
    ]:
        r = {"bill_id": "HB1", "source_sha256": sha, "fetched_at_utc": fetched}
        for m in hc.MARKERS:
            r[f"last_{m}_action"] = text if m == "house" else None
            r[f"last_{m}_action_date"] = d if m == "house" else None
        rows.append(r)
    pl.DataFrame(rows).write_parquet(part / "x.parquet")
    return base


def test_bills_actions_keep_versions_written_by_the_snapshot_and_dates_up_to_the_day(tmp_path):
    base = bronze_bills(tmp_path)
    through = dt.datetime(2027, 1, 13, 3, 17, tzinfo=UTC)
    seen = hc.bills_actions(base, "20271", through, DAY)
    assert seen == {"HB1": {("2026-12-10", "committee referral pending")}}
    late = hc.bills_actions(base, "20271", dt.datetime(2027, 1, 14, tzinfo=UTC), DAY)
    assert late == seen  # v2's action is dated after the as-of day


def test_a_version_fetched_after_the_snapshot_was_not_seen_by_option_b(tmp_path):
    """Seen means fetched by the snapshot's time, whatever the version's Last-Modified."""
    base = bronze_bills(tmp_path)
    assert hc.bills_actions(base, "20271", dt.datetime(2027, 1, 12, 14, tzinfo=UTC), DAY) == {}


def history_db(tmp_path, listed=("HB1", "HB2", "HB3")) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(str(tmp_path / "hist.duckdb"))
    con.execute("CREATE TABLE stg_lis_history (session_code VARCHAR, bill_number VARCHAR)")
    con.executemany("INSERT INTO stg_lis_history VALUES ('20271', ?)", [[b] for b in listed])
    con.execute("""CREATE TABLE fact_bill_event (session_code VARCHAR, bill_number VARCHAR,
                   event_date DATE, raw_text VARCHAR, is_provisional BOOLEAN)""")
    con.executemany(
        "INSERT INTO fact_bill_event VALUES ('20271', ?, ?, ?, ?)",
        [
            ["HB1", dt.date(2026, 12, 10), "Prefiled and ordered printed", False],
            ["HB1", dt.date(2026, 12, 10), "Referred to Committee on Courts of Justice", False],
            ["HB1", dt.date(2027, 1, 13), "Reported", False],  # after the day: not counted
            ["HB2", dt.date(2026, 12, 11), "Committee Referral Pending", True],
        ],
    )
    return con


def test_history_actions_take_only_history_events_up_to_the_day(tmp_path):
    con = history_db(tmp_path)
    got = hc.history_actions(con, "20271", DAY)
    assert got == {
        "HB1": {
            ("2026-12-10", "prefiled and ordered printed"),
            ("2026-12-10", "referred to committee on courts of justice"),
        }
    }


def test_the_check_waits_until_history_covers_the_day_and_lists_every_bill(tmp_path):
    con = history_db(tmp_path, listed=("HB1",))
    with pytest.raises(hc.NotYet, match="covers 2027-01-11, before"):
        hc.history_ready(con, "20271", DAY, dt.date(2027, 1, 11), ["20271:HB1"])
    with pytest.raises(hc.NotYet, match="does not list 1 of the 2 bills"):
        hc.history_ready(con, "20271", DAY, DAY, ["20271:HB1", "20271:HB2"])
    hc.history_ready(con, "20271", DAY, DAY, ["20271:HB1"])


def test_a_full_run_reports_the_moves_and_never_touches_the_audit_log(audit_dir, tmp_path):
    before = tree_hash(audit_dir)
    base = bronze_bills(tmp_path)

    def rebuild(day):
        return history_db(tmp_path)

    def score(con, day, version):
        assert version == "v1.0.0"  # the model that made the published forecast
        return {
            "20271:HB1": {"p_law": 0.52, "stage": 0},  # the referral History has
            "20271:HB2": {"p_law": 0.51, "stage": 0},
            "20271:HB3": {"p_law": 0.20, "stage": 0},
        }

    out = tmp_path / "out"
    results = hc.run(
        audit_dir,
        out,
        threshold=0.10,
        rebuild=rebuild,
        score=score,
        bills_seen=lambda day, through: hc.bills_actions(base, "20271", through, day),
        history_seen=lambda con, day: hc.history_actions(con, "20271", day),
        cover=DAY,
        ready=lambda con, day, cov, bills: hc.history_ready(con, "20271", day, cov, bills),
    )
    s = results["2027-01-12"]["stats"]
    assert s["n_compared"] == 3 and s["n_large"] == 1
    assert s["max_abs_move"] == pytest.approx(0.21) and s["median_abs_move"] == pytest.approx(0.01)
    top = results["2027-01-12"]["rows"][0]
    assert top["bill_key"] == "20271:HB1"
    assert any("referred to committee on courts of justice" in r for r in top["reasons"])
    assert tree_hash(audit_dir) == before  # published snapshots unchanged
    report = (out / "report.md").read_text()
    assert "maximum 21.0" in report and "20271:HB1: 31.0% -> 52.0%" in report
    assert (out / "moves.csv").read_text().count("\n") == 4


def test_no_option_b_snapshot_means_nothing_to_compare(tmp_path):
    d = tmp_path / "audit"
    audit.write(
        d,
        [row(1, 0.4)],
        META | {"as_of_rule": {"source": "history"}},
        dt.datetime(2027, 1, 20, tzinfo=UTC),
    )
    with pytest.raises(hc.NotYet, match="no option B snapshot"):
        hc.run(
            d,
            tmp_path / "o",
            threshold=0.1,
            rebuild=None,
            score=None,
            bills_seen=None,
            history_seen=None,
            cover=DAY,
            ready=None,
        )
