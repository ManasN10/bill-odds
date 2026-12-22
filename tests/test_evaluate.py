"""Backtest evaluation (D-55): the headline product, rolling calibration, paired scores."""

from datetime import date

import numpy as np
import polars as pl
import pytest

from model import evaluate as ev


def test_the_headline_multiplies_only_the_stages_above_the_bills_stage():
    frame = pl.DataFrame({
        "bill_key": ["A", "B"], "snapshot_date": [date(2025, 2, 1)] * 2, "current_stage": [0, 2],
    })  # fmt: skip
    stage = pl.DataFrame({
        "fold": [2025] * 6,
        "bill_key": ["A", "A", "A", "A", "B", "B"],
        "snapshot_date": [date(2025, 2, 1)] * 6,
        "stage": [1, 2, 3, 4, 3, 4],
        "p": [0.5, 0.8, 0.9, 0.95, 0.7, 0.9],
    })  # fmt: skip
    out = ev.headline(stage, frame, "p").sort("bill_key")
    assert out["p_headline"].to_list() == pytest.approx([0.5 * 0.8 * 0.9 * 0.95, 0.7 * 0.9])


def test_rolling_calibration_fits_on_earlier_folds_only():
    rng = np.random.default_rng(0)
    folds = np.repeat([2019, 2020, 2021], 2000)
    p = rng.uniform(0.05, 0.95, folds.size)
    y = (rng.random(folds.size) < p).astype(float)
    out = ev._rolling_fit_apply("platt", folds, p, y, np.ones(folds.size, bool))
    y2 = y.copy()
    y2[folds == 2021] = 1 - y2[folds == 2021]
    again = ev._rolling_fit_apply("platt", folds, p, y2, np.ones(folds.size, bool))
    assert np.array_equal(out[folds == 2021], again[folds == 2021])
    assert not np.array_equal(out[folds == 2020], out[folds == 2021][:2000])


def test_checkpoint_scores_compare_every_model_on_the_same_bills():
    rng = np.random.default_rng(1)
    n = 300
    y = (rng.random(n) < 0.4).astype(int)
    table = pl.DataFrame({"bill_key": [f"B{i}" for i in range(n)], "enacted": y})
    for m in ev.MODELS:
        noise = rng.uniform(0.2, 0.6, n) if m != "staged" else np.where(y == 1, 0.7, 0.2)
        table = table.with_columns(pl.Series(f"p_{m}", noise))
    score, reps = ev.score_checkpoint(table, seed=3)
    assert score["n_bills"] == score["n_rows"] == n
    b3 = score["models"]["B3"]
    assert b3["bss_B3"] == 0 and b3["brier_minus_B3_ci"] == [0.0, 0.0]
    staged = score["models"]["staged"]
    assert staged["brier_minus_B3_ci"][1] < 0  # clearly better, on paired resamples
    assert reps["staged"]["brier"].shape == (ev.N_BOOT,)


def test_the_bootstrap_keeps_companion_bills_together():
    clusters = np.array(["g1", "g1", "b3", "b4", "g5", "g5", "g5"])
    for ix in ev._boot_indices(clusters, seed=11)[:50]:
        counts = np.bincount(ix, minlength=clusters.size)
        assert counts[0] == counts[1]
        assert counts[4] == counts[5] == counts[6]


def test_a_checkpoint_with_two_rows_for_one_bill_is_refused():
    table = pl.DataFrame({"bill_key": ["A", "A"], "enacted": [1, 1]})
    with pytest.raises(ValueError, match="one row per bill"):
        ev.score_checkpoint(table, seed=0)


def _fold(staged: float, b3: float) -> dict:
    models = {"staged": {"brier": staged}, "B3": {"brier": b3}}
    return {"checkpoints": {c: {"models": models} for c in ev.CHECKPOINTS}}


def test_folds_that_lose_to_b3_are_named_even_when_the_mean_wins():
    folds = {"2019": _fold(0.20, 0.25), "2020": _fold(0.26, 0.25), "2021": _fold(0.21, 0.24)}
    losing = ev.folds_losing_to_b3(folds)
    assert losing["at_filing"] == [("2020", 0.26, 0.25)]
    assert set(losing) == set(ev.CHECKPOINTS)


def test_the_b3_verdict_always_says_it_is_a_mean_over_folds():
    win = {"brier": 0.2, "log_loss": 0.6, "brier_minus_B3_ci": [-0.02, -0.01],
           "log_loss_minus_B3_ci": [-0.03, -0.02]}  # fmt: skip
    b3 = {"brier": 0.22, "log_loss": 0.63}
    pooled = {c: {"staged": win, "B3": b3} for c in ev.CHECKPOINTS}
    text = ev.verdict_text(pooled)
    assert text.startswith("**On average over the seven folds, the staged model beats B3 at "
                           "every checkpoint**")  # fmt: skip
    tie = dict(win, brier_minus_B3_ci=[-0.01, 0.01])
    pooled["launch"] = {"staged": tie, "B3": b3}
    text = ev.verdict_text(pooled)
    assert "clearly beats B3 only at at_filing, crossover_eve, adjournment_eve" in text
    assert "every checkpoint" not in text


def test_a_bin_is_flagged_only_when_its_forecast_is_outside_the_wilson_interval():
    inside = {"mean_p": 0.25, "wilson_lo": 0.20, "wilson_hi": 0.30}
    low = {"mean_p": 0.25, "wilson_lo": 0.27, "wilson_hi": 0.33}  # forecast too low
    assert ev.miscalibrated_bins([inside, low]) == [low]


def test_reports_refuse_a_result_that_holds_the_test_session(tmp_path, monkeypatch):
    """A saved result with a 2026 fold can never be written out as the 2019-2025 backtest."""
    monkeypatch.setattr(ev, "RESULT", tmp_path / "result.json")
    monkeypatch.setattr(ev, "REPORT_DIR", tmp_path / "reports")
    folds = {str(y): {} for y in range(2019, 2027)}
    with pytest.raises(ValueError, match="not a backtest result"):
        ev.write_reports({"folds": folds})
    assert not (tmp_path / "reports").exists() and not (tmp_path / "result.json").exists()


def test_the_unified_government_folds_come_from_the_political_config():
    # 2020 and 2021: one party held the governorship and both chambers, as in 2027.
    assert ev.unified_government_folds() == ["2020", "2021"]
