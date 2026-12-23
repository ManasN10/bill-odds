"""The live scorer's candidate path (3.9): the as-of rule (D-50 as amended), the shared
feature reader, the scoring rows, and the snapshot's hash chain."""

import datetime as dt
import gzip
import json
from pathlib import Path

import polars as pl
import pytest

from model import asof, publish
from model import matrix as mx
from model import score_live as sl
from model import splits as sp

UTC = dt.UTC


# ------------------------------------------------------------------ the as-of rule (D-50)


@pytest.mark.parametrize("last_modified, covers", [
    # summer (EDT, UTC-4): the real 2027 file, 9:00 PM on Jul 29 Eastern
    ("2026-07-30T01:00:01", "2026-07-29"),
    # winter (EST, UTC-5), around midnight Eastern: 11:30 PM and 12:30 AM
    ("2027-01-14T04:30:00", "2027-01-13"),
    ("2027-01-14T05:30:00", "2027-01-13"),  # 00:30 Jan 14 is before 6 PM: only Jan 13
    # around midnight UTC: 7:00 PM Eastern is still the previous Eastern date
    ("2027-01-14T00:00:00", "2027-01-13"),
    # around 6 PM Eastern (23:00 UTC in winter)
    ("2027-01-13T22:59:59", "2027-01-12"),  # 5:59:59 PM: the day is not over
    ("2027-01-13T23:00:00", "2027-01-13"),  # 6:00 PM: it covers the day
    # 6 PM in summer is 22:00 UTC
    ("2026-07-29T21:59:59", "2026-07-28"),
    ("2026-07-29T22:00:00", "2026-07-29"),
])  # fmt: skip
def test_history_covers_its_eastern_date_only_from_6_pm(last_modified, covers):
    t = dt.datetime.fromisoformat(last_modified).replace(tzinfo=UTC)
    assert asof.covered_date(t, 18) == dt.date.fromisoformat(covers)


def test_the_eastern_date_of_a_utc_time_around_midnight():
    assert asof.eastern_date(dt.datetime(2027, 1, 14, 4, 59, tzinfo=UTC)) == dt.date(2027, 1, 13)
    assert asof.eastern_date(dt.datetime(2027, 1, 14, 5, 0, tzinfo=UTC)) == dt.date(2027, 1, 14)
    with pytest.raises(ValueError):
        asof.eastern_date(dt.datetime(2027, 1, 14, 5, 0))


LOADED = "a" * 64  # the SHA-256 of the History file the warehouse holds, in these tests


def _manifest(tmp_path: Path, *records: dict) -> Path:
    path = tmp_path / "manifest.jsonl"
    base = {"file": "History", "session_code": "20271", "status": 200, "sha256": LOADED}
    path.write_text("".join(json.dumps({**base, **r}) + "\n" for r in records))
    return path


def _site(tmp_path: Path, max_lag: int = 2) -> Path:
    path = tmp_path / "site.yaml"
    path.write_text(f"publish:\n  history_day_complete_hour_et: 18\n"
                    f"  history_max_lag_days: {max_lag}\n")  # fmt: skip
    return path


def _resolve(tmp_path, now, records, **kw):
    return asof.resolve("20271", now, manifest=_manifest(tmp_path, *records),
                        site_yaml=_site(tmp_path), history_sha=LOADED, **kw)  # fmt: skip


FRESH = {"fetched_at_utc": "2027-01-14T13:00:00Z", "last_modified": "Thu, 14 Jan 2027 01:30:00 GMT"}


def test_the_rule_gives_the_day_history_covers_and_is_publishable(tmp_path):
    a = _resolve(tmp_path, dt.datetime(2027, 1, 14, 13, 5, tzinfo=UTC), [FRESH])
    assert (a.as_of, a.history_cover_date) == (dt.date(2027, 1, 13), dt.date(2027, 1, 13))
    assert a.publishable and not a.override and a.lag_days == 1


def test_a_missing_last_modified_refuses_and_never_falls_back_to_the_fetch_time(tmp_path):
    record = {"fetched_at_utc": "2027-01-14T13:00:00Z", "last_modified": None}
    with pytest.raises(asof.AsOfError, match="no Last-Modified"):
        _resolve(tmp_path, dt.datetime(2027, 1, 14, 13, 5, tzinfo=UTC), [record])


def test_no_history_fetch_refuses(tmp_path):
    with pytest.raises(asof.AsOfError, match="no successful History.csv fetch"):
        _resolve(tmp_path, dt.datetime(2027, 1, 14, tzinfo=UTC), [])


def test_the_file_the_warehouse_holds_decides_not_the_newest_fetch(tmp_path):
    """A newer download that was rejected, or not yet loaded into bronze, records a newer
    Last-Modified; it must not move the as-of date (leakage audit, 2026-12-22)."""
    lm12, lm14 = "Tue, 12 Jan 2027 01:30:00 GMT", "Thu, 14 Jan 2027 01:30:00 GMT"
    loaded = {"fetched_at_utc": "2027-01-12T13:00:00Z", "last_modified": lm12}
    later_304 = {"fetched_at_utc": "2027-01-13T13:00:00Z", "status": 304, "last_modified": lm12}
    rejected = {"fetched_at_utc": "2027-01-14T13:00:00Z", "status": "rejected", "sha256": None,
                "last_modified": lm14}  # fmt: skip
    not_loaded = {"fetched_at_utc": "2027-01-14T14:00:00Z", "sha256": "b" * 64,
                  "last_modified": lm14}  # fmt: skip
    records = [rejected, loaded, not_loaded, later_304]
    lm = asof.history_last_modified("20271", LOADED, _manifest(tmp_path, *records))
    assert lm == dt.datetime(2027, 1, 12, 1, 30, tzinfo=UTC)
    # the loaded file covers Jan 11, three days old on Jan 14: refused as stale, not "fresh"
    with pytest.raises(asof.AsOfError, match="covers 2027-01-11"):
        _resolve(tmp_path, dt.datetime(2027, 1, 14, 15, 0, tzinfo=UTC), records)


def test_a_loaded_file_with_no_successful_fetch_on_record_refuses(tmp_path):
    other = {**FRESH, "sha256": "b" * 64}
    with pytest.raises(asof.AsOfError, match="SHA-256 the warehouse holds"):
        _resolve(tmp_path, dt.datetime(2027, 1, 14, 13, 5, tzinfo=UTC), [other])


def test_the_loaded_history_sha_is_the_latest_bronze_part(tmp_path):
    import duckdb

    parts = tmp_path / "session_code=20271"
    parts.mkdir()
    for name, sha, t in (("p1", "a" * 64, "2027-01-12 13:00:00"),
                         ("p2", "c" * 64, "2027-01-13 13:00:00")):  # fmt: skip
        duckdb.sql(f"COPY (SELECT '{sha}' AS source_sha256, "
                   f"TIMESTAMPTZ '{t}+00' AS fetched_at_utc) "
                   f"TO '{parts / name}.parquet' (FORMAT parquet)")  # fmt: skip
    assert asof.loaded_history_sha("20271", tmp_path) == "c" * 64
    with pytest.raises(asof.AsOfError, match="no History.csv in bronze"):
        asof.loaded_history_sha("20281", tmp_path)


@pytest.mark.parametrize("now, refused", [
    (dt.datetime(2027, 1, 15, 13, 0, tzinfo=UTC), False),  # covers Jan 13, today Jan 15: lag 2
    (dt.datetime(2027, 1, 16, 4, 59, tzinfo=UTC), False),  # 11:59 PM Jan 15 Eastern: still 2
    (dt.datetime(2027, 1, 16, 5, 0, tzinfo=UTC), True),  # midnight Eastern: Jan 16, lag 3
])  # fmt: skip
def test_a_history_file_too_old_to_be_live_refuses_without_the_override(tmp_path, now, refused):
    if refused:
        with pytest.raises(asof.AsOfError, match="history_max_lag_days"):
            _resolve(tmp_path, now, [FRESH])
    else:
        assert _resolve(tmp_path, now, [FRESH]).lag_days == 2


def test_the_override_is_dry_run_only_recorded_and_never_publishable(tmp_path):
    stale = {
        "fetched_at_utc": "2026-12-22T14:07:03Z",
        "last_modified": "Thu, 30 Jul 2026 01:00:01 GMT",
    }
    now = dt.datetime(2026, 12, 22, 16, 0, tzinfo=UTC)
    with pytest.raises(asof.AsOfError, match="history_max_lag_days"):
        _resolve(tmp_path, now, [stale])
    with pytest.raises(asof.AsOfError, match="only with --dry-run"):
        _resolve(tmp_path, now, [stale], override=dt.date(2026, 12, 21))
    a = _resolve(tmp_path, now, [stale], override=dt.date(2026, 12, 21), dry_run=True)
    assert a.override and not a.publishable
    assert (a.as_of, a.history_cover_date) == (dt.date(2026, 12, 21), dt.date(2026, 7, 29))
    assert a.to_json()["override"] is True and a.to_json()["publishable"] is False
    # an override before History's coverage cuts the provisional events at the override
    early = _resolve(tmp_path, now, [stale], override=dt.date(2026, 7, 1), dry_run=True)
    assert early.history_cover_date == dt.date(2026, 7, 1)
    with pytest.raises(asof.AsOfError, match="after today"):
        _resolve(tmp_path, now, [stale], override=dt.date(2026, 12, 23), dry_run=True)


def test_the_committed_freshness_config_has_both_values():
    assert asof.freshness_config() == (18, 2)


# ----------------------------------------------------------------------- the command line


def test_the_candidate_and_the_override_need_a_dry_run():
    with pytest.raises(SystemExit):
        sl.main(["--model", "candidate"])
    with pytest.raises(SystemExit):
        sl.main(["--model", "candidate", "--as-of", "2026-12-21"])
    with pytest.raises(ValueError, match="dry run only"):  # not only the command line
        sl.run_candidate(dt.date(2026, 12, 21), dry_run=False)


def test_the_override_is_refused_for_the_baseline_the_pipeline_runs():
    with pytest.raises(SystemExit):
        sl.main(["--model", "baseline2", "--dry-run", "--as-of", "2026-12-21"])


def test_a_refused_as_of_stops_before_any_build(monkeypatch):
    def refuse(*a, **k):
        raise asof.AsOfError("stale")

    def no_build(*a, **k):
        raise AssertionError("built after a refusal")

    monkeypatch.setattr(sl.asof_rule, "resolve", refuse)
    monkeypatch.setattr(sl, "build_live_warehouse", no_build)
    assert sl.main(["--model", "candidate", "--dry-run"]) == 2


def test_the_candidate_is_the_model_the_one_time_test_scored():
    fold = sl.candidate_fold()
    assert fold.target_year == 2026 and fold.train_years == tuple(range(2016, 2026))


# ------------------------------------------------------------------------- scoring rows


def _rows(*rows):
    return pl.DataFrame(rows, schema=["bill_key", "snapshot_date", "current_stage"], orient="row")


def test_before_day_1_a_bill_is_scored_on_its_latest_forecast_row():
    d = dt.date
    frame = _rows(("A", d(2026, 12, 1), 0), ("A", d(2026, 12, 15), 0), ("B", d(2026, 12, 21), 0))
    got = sl.scoring_rows(frame, d(2026, 12, 21), day_1=d(2027, 1, 13))
    assert got.select("bill_key", "snapshot_date").rows() == [("A", d(2026, 12, 15)),
                                                               ("B", d(2026, 12, 21))]  # fmt: skip


def test_from_day_1_only_the_as_of_days_row_is_scored():
    d = dt.date
    frame = _rows(("A", d(2027, 1, 20), 1), ("A", d(2027, 1, 21), 1), ("B", d(2027, 1, 20), 0))
    got = sl.scoring_rows(frame, d(2027, 1, 21), day_1=d(2027, 1, 13))
    assert got["bill_key"].to_list() == ["A"]  # B has no row today: past a deadline


# --------------------------------------------------------------------- the snapshot


def _meta(as_of="2027-01-13", override=False):
    return {"model_version": "candidate-test", "session_code": "20271", "publishable": False,
            "as_of": {"as_of": as_of, "override": override,
                      "publishable": not override}}  # fmt: skip


def _snap(p):
    return [{"bill_key": "20271:HB1", "current_stage": 0, "p_law": p, "p1": 0.6, "p2": 0.8,
             "p3": 0.9, "p4": 0.95, "status": "open", "trajectory": []},
            {"bill_key": "20271:HB2", "current_stage": None, "p_law": None, "p1": None,
             "p2": None, "p3": None, "p4": None, "status": "failed", "trajectory": []}]  # fmt: skip


def _read(run: Path) -> list[dict]:
    import csv

    with gzip.open(run / "forecasts.csv.gz", "rt") as fh:
        return list(csv.DictReader(fh))


def test_snapshots_chain_their_manifests_and_compare_with_the_one_24_hours_earlier(tmp_path):
    t0 = dt.datetime(2027, 1, 14, 13, 0, tzinfo=UTC)
    first = sl.write_candidate_snapshot(_snap(0.40), [], _meta(), t0, tmp_path)
    rows = _read(first)
    assert list(rows[0]) == list(sl.SNAPSHOT_COLUMNS) and rows[0]["delta_24h"] == ""
    m1 = json.loads((first / "manifest.json").read_text())
    assert m1["previous_manifest_sha256"] is None and m1["n_rows"] == 2
    assert m1["forecasts_sha256"] == sl._sha256(first / "forecasts.csv.gz")
    # an hour later: no snapshot near 24 hours earlier, so no delta, but the chain continues
    t1 = t0 + dt.timedelta(hours=1)
    second = sl.write_candidate_snapshot(_snap(0.45), [], _meta(), t1, tmp_path)
    assert _read(second)[0]["delta_24h"] == ""
    m2 = json.loads((second / "manifest.json").read_text())
    assert m2["previous_manifest_sha256"] == sl._sha256(first / "manifest.json")
    # a day later, as of the next day: the delta is against the previous as-of day's snapshot
    # generated nearest to 24 hours before (t0, not t1)
    third = sl.write_candidate_snapshot(_snap(0.50), [], _meta("2027-01-14"),
                                        t0 + dt.timedelta(hours=24), tmp_path)  # fmt: skip
    assert float(_read(third)[0]["delta_24h"]) == pytest.approx(0.10)
    assert _read(third)[1]["delta_24h"] == ""  # a resolved bill has no forecast to compare
    m3 = json.loads((third / "manifest.json").read_text())
    assert m3["delta_24h_against"] == t0.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_no_delta_after_a_missed_night(tmp_path):
    """Snapshots 24 hours apart whose as-of days are two days apart: no 24-hour change."""
    t0 = dt.datetime(2027, 1, 14, 13, 0, tzinfo=UTC)
    sl.write_candidate_snapshot(_snap(0.40), [], _meta("2027-01-12"), t0, tmp_path)
    run = sl.write_candidate_snapshot(_snap(0.50), [], _meta("2027-01-14"),
                                      t0 + dt.timedelta(hours=24), tmp_path)  # fmt: skip
    assert _read(run)[0]["delta_24h"] == ""


def test_override_runs_keep_their_own_folder_and_are_never_publishable():
    assert not sl.LIVE_SNAPSHOTS.is_relative_to(sl.OVERRIDE_DIR)
    assert not sl.LIVE_WEB.is_relative_to(sl.OVERRIDE_DIR)


def test_an_override_snapshot_is_marked_and_not_publishable(tmp_path):
    t0 = dt.datetime(2027, 1, 14, 13, 0, tzinfo=UTC)
    run = sl.write_candidate_snapshot(_snap(0.50), [], _meta(override=True), t0, tmp_path)
    manifest = json.loads((run / "manifest.json").read_text())
    assert run.name.endswith("_override") and manifest["publishable"] is False
    assert manifest["as_of"]["publishable"] is False


def test_a_snapshot_is_never_overwritten(tmp_path):
    t0 = dt.datetime(2027, 1, 14, 13, 0, tzinfo=UTC)
    sl.write_candidate_snapshot(_snap(0.40), [], _meta(), t0, tmp_path)
    with pytest.raises(FileExistsError):
        sl.write_candidate_snapshot(_snap(0.41), [], _meta(), t0, tmp_path)


def test_a_bill_past_its_deadline_is_named_by_the_deadline_that_passed(warehouse):
    """The scorer's "past_deadline" (open by the record, no row today) becomes "awaiting
    official record" with the deadline the spine applied: on 2025 crossover day, a bill its own
    chamber never passed is past crossover."""
    crossover = warehouse.execute(
        "SELECT crossover_date FROM dim_session WHERE session_code = '20251'"
    ).fetchone()[0]
    key = warehouse.execute(
        """SELECT b.bill_key FROM dim_bill AS b WHERE b.session_code = '20251' AND b.is_in_scope
           AND NOT EXISTS (SELECT 1 FROM fact_bill_event AS e WHERE e.bill_key = b.bill_key
                           AND e.milestone IN ('M2', 'M3', 'M4') AND e.event_date <= ?)
           ORDER BY b.bill_key LIMIT 1""", [crossover]).fetchone()[0]  # fmt: skip
    got = publish.deadline_passed(warehouse, "20251", crossover, [key])
    assert got[key].deadline == "crossover" and got[key].deadline_date == crossover


def test_a_bill_the_rules_do_not_explain_stops_the_web_tree(warehouse):
    """Fail loud (invariant 9): a past-deadline bill no deadline rule explains is a disagreement
    between the scorer and the rules, never shown as awaiting a guessed deadline."""
    day_1 = warehouse.execute(
        "SELECT day_1 FROM dim_session WHERE session_code = '20251'"
    ).fetchone()[0]
    key = warehouse.execute("SELECT min(bill_key) FROM dim_bill WHERE session_code = '20251'"
                            ).fetchone()[0]  # fmt: skip
    with pytest.raises(ValueError, match="no rule applies"):
        publish.deadline_passed(warehouse, "20251", day_1, [key])


# ------------------------------------------------- one feature path (training/serving parity)


def test_the_live_reader_returns_the_training_readers_rows(warehouse):
    """The same SELECT of the same table: on the training warehouse, the live rows of 2025 up
    to crossover day are the training rows of those days, column for column."""
    feats = [f.name for f in mx.active_features()]
    day = dt.date(2025, 2, 4)
    live = mx.add_congestion(sp.live_frame(warehouse, 2025, day, feats))
    train = mx.add_congestion(sp.fold_frame(warehouse, [2025], feats))
    train = train.filter(pl.col("snapshot_date") <= day).select(live.columns)
    assert live.height > 10_000
    assert live.sort("bill_key", "snapshot_date").equals(train.sort("bill_key", "snapshot_date"))


def test_the_live_reader_refuses_the_test_session(warehouse):
    with pytest.raises(sp.TestSessionError):
        sp.live_frame(warehouse, 2026, dt.date(2026, 2, 1), ["current_stage"])


@pytest.mark.slow
@pytest.mark.parametrize("day, n_rows", [
    # 2025 crossover day, in session
    (dt.date(2025, 2, 4), 1069),
    # Sunday Mar 2, after adjournment: its last action was on Friday Feb 28, the D-50 case of
    # History whose newest event is two days old. Hundreds of bills had passed both chambers
    # and waited for LIS to record their enrollment (Mar 7); they stay open (D-57, option b).
    (dt.date(2025, 3, 2), 915),
    # An even-year session, a week after adjournment (Mar 9): LIS recorded its enrollments on
    # Mar 25, the longest wait in 2016-2025 (D-57).
    (dt.date(2024, 3, 16), 950),
    # 2021: the regular session ran on as Special Session I, which ended on Mar 1; LIS recorded
    # the first enrollments after it on Mar 9. The special-session rule must not date the
    # deaths of bills that passed both chambers before the enrollment cut-off (D-57, audit).
    (dt.date(2021, 3, 5), 515),
], ids=["crossover", "two_days_after_last_event", "even_year_week_after_adjournment",
        "special_session_before_enrollment"])  # fmt: skip
def test_a_live_build_as_of_a_day_gives_the_training_rows_and_predictions_of_that_day(
    warehouse, tmp_path, day, n_rows
):
    """Parity end to end: rebuild the session as of `day` through the live build's own function,
    read it with the live reader, and compare with the training warehouse's rows of that day and
    a stage model's predictions on them."""
    from model import train as tr

    year = day.year
    a = asof.AsOf(day, day, f"{day}T23:00:00Z", override=False, publishable=True, lag_days=0)
    db = sl.build_live_warehouse(a, tmp_path / "live.duckdb")  # the live build, assertions on
    import duckdb

    feats = [f.name for f in mx.active_features()]
    with duckdb.connect(str(db), read_only=True) as con:
        live = mx.add_congestion(sp.live_frame(con, year, day, feats))
        through = con.execute("SELECT data_through_date FROM dim_session "
                              "WHERE session_code = ?", [f"{year}1"]).fetchone()[0]  # fmt: skip
    assert through == day  # the as-of day, not the latest event date (D-50)
    live = live.filter(pl.col("snapshot_date") == day)
    train = mx.add_congestion(sp.fold_frame(warehouse, [year], feats))
    train = train.filter(pl.col("snapshot_date") == day)
    assert live.height == train.height == n_rows
    assert live.sort("bill_key").equals(train.select(live.columns).sort("bill_key"))
    frame = tr.load_frame(warehouse).filter(pl.col("session_year").is_in([year - 2, year - 1]))
    cfg = tr.LinearConfig(C=0.01, half_life=None)
    model = tr.fit_stage(frame, 4, cfg, year, tr.features_for(cfg))
    assert (model.predict(live.sort("bill_key")) == model.predict(train.sort("bill_key"))).all()
