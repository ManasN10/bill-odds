"""Calibration (D-55)."""

import math

import numpy as np
import pytest

from model import calibrate as cal


def _overconfident(n: int = 20000, seed: int = 1):
    """True probability q; the model says something more extreme than q."""
    rng = np.random.default_rng(seed)
    q = rng.uniform(0.05, 0.95, n)
    y = (rng.random(n) < q).astype(float)
    p = cal.sigmoid(2.0 * cal.logit(q))  # twice the log-odds: overconfident
    return p, y, q


def test_platt_recovers_the_shrinkage_of_an_overconfident_model():
    p, y, _ = _overconfident()
    a, b = cal.fit_platt(p, y)
    assert a == pytest.approx(0, abs=0.05) and b == pytest.approx(0.5, abs=0.03)


def test_calibrated_forecasts_lower_log_loss_and_stay_inside_the_clip():
    p, y, _ = _overconfident()
    raw = -np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))
    for kind in ("platt", "isotonic"):
        c = cal.fit(kind, p, y).apply(p)
        assert c.min() >= 0.005 and c.max() <= 0.995
        assert -np.mean(y * np.log(c) + (1 - y) * np.log(1 - c)) < raw


def test_rolling_calibration_never_uses_the_fold_it_calibrates():
    p, y, _ = _overconfident(3000)
    folds = np.repeat([2019, 2020, 2021], 1000)
    out = cal.rolling("platt", folds, p, y)
    assert np.array_equal(out[:1000], cal.clip(p[:1000]))  # first fold: nothing earlier
    # changing 2021's outcomes changes nothing in 2021's calibrated forecasts
    y2 = y.copy()
    y2[2000:] = 1 - y2[2000:]
    assert np.array_equal(cal.rolling("platt", folds, p, y2)[2000:], out[2000:])


def test_reconciled_funnel_multiplies_to_the_headline_and_no_stage_exceeds_one():
    stages = [0.6, 0.8, 0.95]
    for headline in (0.30, 0.6, 0.9):
        out = cal.reconcile_funnel(stages, headline)
        assert math.prod(out) == pytest.approx(headline)
        assert all(0 < x <= 1 for x in out)
    assert cal.reconcile_funnel([0.6, 0.8, 0.95], 0.75)[2] == 1.0
