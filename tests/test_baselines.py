"""Baseline 2 and the live scorer (walking skeleton, D-51)."""

from datetime import date

import polars as pl
import pytest

from model import baselines
from model.score_live import live_session_code, score_session, stage_as_of
from model.splits import backtest_folds


def test_smoothing_adds_one_success_and_one_failure():
    assert baselines.smoothed(0, 0) == 0.5
    assert baselines.smoothed(3, 4) == pytest.approx(4 / 6)
    assert 0 < baselines.smoothed(0, 10) < baselines.smoothed(10, 10) < 1


def _toy_train() -> pl.DataFrame:
    """Bills A-E in divided government; A sits at stage 0 for 30 days and is counted once."""
    rows = [("A", 0, True, False, 1)] * 30 + [
        ("B", 0, True, False, 0), ("C", 0, False, True, 0), ("D", 0, False, True, 0),
        ("D", 2, False, True, 0), ("E", 2, True, False, 1),
    ]  # fmt: skip
    cols = ["bill_key", "current_stage", "patron_is_majority", "patron_matches_governor_party",
            "enacted"]  # fmt: skip
    frame = pl.DataFrame(rows, schema=cols, orient="row")
    return frame.with_columns(pl.lit(False).alias("unified_government"),
                              pl.lit(True).alias("is_short_session"))  # fmt: skip


def test_each_bill_counts_once_per_cell_not_once_per_day():
    b1 = baselines.fit(baselines.B1, _toy_train())
    assert b1.row(0, named=True) == {"n_bills": 5, "n_enacted": 2, "p_enacted": 3 / 7}
    b2 = baselines.fit(baselines.B2, _toy_train())
    assert b2.select("current_stage", "n_bills", "n_enacted").rows() == [(0, 4, 1), (2, 2, 1)]


def test_b3_shrinks_toward_its_stage_rate_and_fills_an_empty_cell_with_it():
    train = _toy_train()
    rows = pl.DataFrame({
        "current_stage": [0, 0], "patron_is_majority": [True, True],
        "patron_matches_governor_party": [False, False], "unified_government": [False, True],
        "enacted": [0, 0],
    })  # fmt: skip
    out = baselines.predict(baselines.B3, train, rows)
    p_stage0 = (1 + 1) / (4 + 2)  # 1 of 4 stage-0 bills enacted, Laplace
    # Majority, not the governor's party, divided: A and B, one enacted; plus two imaginary
    # bills at p_stage0.
    assert out["p"][0] == pytest.approx((1 + 2 * p_stage0) / (2 + 2))
    # Unified government never appears in training: the stage rate, flagged as unseen.
    assert out["p"][1] == pytest.approx(p_stage0)
    assert out["seen_cell"].to_list() == [True, False]


def _toy_checkpoint_train() -> pl.DataFrame:
    """F leaves stage 0 at once and is enacted; S and T are still at stage 0 on crossover eve
    and fail. All in divided government, patrons in the majority."""
    rows = [
        ("F", 0, False, 1), ("F", 1, False, 1),
        ("S", 0, False, 0), ("S", 0, True, 0),
        ("T", 0, False, 0), ("T", 0, True, 0),
    ]  # fmt: skip
    frame = pl.DataFrame(
        rows, schema=["bill_key", "current_stage", "is_crossover_eve", "enacted"], orient="row"
    )
    return frame.with_columns(
        pl.lit(True).alias("is_short_session"),
        pl.lit(True).alias("patron_is_majority"),
        pl.lit(False).alias("patron_matches_governor_party"),
        pl.lit(False).alias("unified_government"),
    )


def test_a_checkpoint_rate_counts_the_bills_open_at_that_checkpoint():
    """Pooled, stage 0 holds F, S and T (1 of 3 enacted). On crossover eve it holds only the
    stalled S and T (0 of 2): the rate the scorecard's population needs."""
    train = _toy_checkpoint_train()
    rows = train.filter(pl.col("is_crossover_eve")).head(1)
    pooled = (1 + 1) / (3 + 2)
    assert baselines.predict(baselines.B2, train, rows)["p"][0] == pytest.approx(pooled)
    at_eve = baselines.predict(baselines.B2, train, rows, "crossover_eve")
    assert at_eve["p"][0] == pytest.approx((0 + 2 * pooled) / (2 + 2))
    assert at_eve["seen_cell"][0]
    # B1 is one rate for every bill, at any checkpoint.
    b1 = baselines.predict(baselines.B1, train, rows, "crossover_eve")["p"][0]
    assert b1 == pytest.approx((1 + 1) / (3 + 2))


def test_an_unseen_b3_regime_gets_its_stages_rate_at_the_same_checkpoint():
    train = _toy_checkpoint_train()
    rows = (
        train.filter(pl.col("is_crossover_eve"))
        .head(1)
        .with_columns(pl.lit(True).alias("unified_government"))
    )
    out = baselines.predict(baselines.B3, train, rows, "crossover_eve")
    stage_at_eve = (0 + 2 * (1 + 1) / (3 + 2)) / (2 + 2)
    assert out["p"][0] == pytest.approx(stage_at_eve)
    assert not out["seen_cell"][0]


def test_b2_refuses_a_cell_it_has_no_bills_for():
    rows = pl.DataFrame({"current_stage": [3], "is_short_session": [True], "enacted": [0]})
    with pytest.raises(baselines.NoCellError):
        baselines.predict(baselines.B2, _toy_train(), rows)


def test_forecasts_do_not_depend_on_the_scored_rows_labels():
    """A baseline is fitted on its training rows only: changing the outcomes of the rows being
    scored changes no forecast."""
    rows = _toy_train().head(8)
    flipped = rows.with_columns((1 - pl.col("enacted")).alias("enacted"))
    for b in baselines.BASELINES:
        p = baselines.predict(b, _toy_train(), rows)["p"]
        assert p.equals(baselines.predict(b, _toy_train(), flipped)["p"])


def test_backtest_scores_every_fold_checkpoint_and_baseline_never_the_test_session(warehouse):
    results = baselines.backtest(warehouse)
    assert results.height == 7 * 4 * 3
    assert set(results["fold"]) == {f.target_year for f in backtest_folds()}
    assert 2026 not in set(results["fold"])
    legiscan = set(results.filter(pl.col("label_source") == "LegiScan")["fold"])
    assert legiscan == {2019, 2020, 2021, 2022}
    assert set(results.filter(pl.col("model") == "B1")["auc"]) == {0.5}


def test_committed_backtest_report_is_what_the_backtest_produces(warehouse, tmp_path):
    """reports/backtest/ is reproducible from the warehouse, byte for byte."""
    baselines.write_backtest(baselines.backtest(warehouse), tmp_path)
    for name in ("baselines.csv", "baselines.md"):
        assert (tmp_path / name).read_bytes() == (baselines.REPORT_DIR / name).read_bytes()


def test_training_years_stop_before_the_test_session():
    """2026 is the one-time test session (invariant 4): no baseline learns from it."""
    years = baselines.training_years()
    assert years[0] == 2016 and years[-1] == 2025
    assert 2026 not in years and 2027 not in years


def test_committed_rates_are_what_the_fit_produces(warehouse, tmp_path):
    """model/priors/baseline2.csv is reproducible from the warehouse, byte for byte."""
    rates = baselines.fit_baseline2(warehouse, baselines.training_years())
    out = tmp_path / "baseline2.csv"
    baselines.write_rates(rates, out)
    assert out.read_bytes() == baselines.BASELINE2_CSV.read_bytes()


def test_fit_counts_only_training_sessions(warehouse):
    rates = baselines.fit_baseline2(warehouse, baselines.training_years())
    n_stage0 = sum(r.n_bills for r in rates if r.current_stage == 0)
    n_training = warehouse.execute(
        """SELECT count(DISTINCT f.bill_key) FROM feat_bill_day f
           JOIN dim_session s USING (session_code)
           WHERE s.session_year BETWEEN 2016 AND 2025 AND f.current_stage = 0"""
    ).fetchone()[0]
    assert n_stage0 == n_training
    assert all(0 < r.p_enacted < 1 for r in rates)


@pytest.mark.parametrize(("session", "day"), [("20201", "2020-02-11"), ("20251", "2025-02-04")])
def test_live_stage_rule_equals_the_current_stage_feature(warehouse, session, day):
    """Training/serving parity: the scorer's stage on d is feat_bill_day's current_stage on d."""
    live = stage_as_of(warehouse, session, date.fromisoformat(day))
    rows = warehouse.execute(
        "SELECT bill_key, current_stage FROM feat_bill_day WHERE snapshot_date = ?", [day]
    ).fetchall()
    assert len(rows) > 500
    assert {k: live.get(k, 0) for k, _ in rows} == dict(rows)


def test_every_live_bill_is_scored_and_resolved_bills_have_no_probability(warehouse):
    rates = baselines.load_rates()
    session = live_session_code()
    as_of, scores = score_session(warehouse, session, rates)
    n_in_scope = warehouse.execute(
        "SELECT count(*) FROM dim_bill WHERE session_code = ? AND is_in_scope", [session]
    ).fetchone()[0]
    assert len(scores) == n_in_scope > 0
    for s in scores:
        if s.status == "open":
            assert 0 < s.p_law < 1
            assert s.trajectory[-1] == (as_of.isoformat(), s.p_law)
        else:
            assert s.p_law is None


def test_an_open_bill_past_the_rated_stages_fails_with_its_name():
    """A stage-4 open bill means the label and the events disagree: stop, and say which bill."""
    import duckdb

    from model.score_live import NoRateError

    con = duckdb.connect()
    con.execute("""CREATE TABLE dim_session AS SELECT '20271' AS session_code,
                   DATE '2027-01-20' AS data_through_date, 46 AS scheduled_length_days""")
    con.execute("""CREATE TABLE fact_bill_event AS SELECT '20271:HB7' AS bill_key,
                   '20271' AS session_code, DATE '2027-01-19' AS event_date, 'M4' AS milestone""")
    con.execute("""CREATE TABLE dim_bill AS SELECT '20271:HB7' AS bill_key, 'HB7' AS bill_number,
                   '20271' AS session_code, TRUE AS is_in_scope""")
    con.execute("""CREATE TABLE label_bill_outcome AS SELECT '20271:HB7' AS bill_key,
                   'open' AS terminal_class""")
    con.execute("""CREATE TABLE feat_bill_day (bill_key VARCHAR, session_code VARCHAR,
                   snapshot_date DATE, current_stage INT, is_short_session BOOLEAN)""")
    rates = {(s, st): 0.5 for s in (True, False) for st in range(4)}
    with pytest.raises(NoRateError, match="HB7: no Baseline 2 rate for stage 4"):
        score_session(con, "20271", rates)


def test_enacted_stage_label_fits_every_route_to_law():
    """Stage 4 covers a signature, no action by the governor, and a veto override alike."""
    from model.web_contract import STAGE_LABELS

    assert STAGE_LABELS[4] == "Became law"
