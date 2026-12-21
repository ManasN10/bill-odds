"""Baseline 2 and the live scorer (walking skeleton, D-51)."""

from datetime import date

import pytest

from model import baselines
from model.score_live import live_session_code, score_session, stage_as_of


def test_smoothing_adds_one_success_and_one_failure():
    assert baselines.smoothed(0, 0) == 0.5
    assert baselines.smoothed(3, 4) == pytest.approx(4 / 6)
    assert 0 < baselines.smoothed(0, 10) < baselines.smoothed(10, 10) < 1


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
