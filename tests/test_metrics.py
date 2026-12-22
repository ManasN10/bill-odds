"""Forecast scores (model/metrics.py)."""

import math

import pytest

from model import metrics


def test_brier_and_log_loss_match_hand_computed_values():
    p, y = [0.8, 0.3, 0.5], [1, 0, 1]
    assert metrics.brier(p, y) == pytest.approx((0.04 + 0.09 + 0.25) / 3)
    expected = -(math.log(0.8) + math.log(0.7) + math.log(0.5)) / 3
    assert metrics.log_loss(p, y) == pytest.approx(expected)


def test_auc_counts_ties_as_half_and_constant_forecasts_score_one_half():
    assert metrics.auc([0.9, 0.1, 0.5, 0.5], [1, 0, 1, 0]) == pytest.approx(0.875)
    assert metrics.auc([0.4] * 5, [1, 0, 1, 0, 0]) == 0.5
    assert metrics.auc([0.1, 0.9], [1, 0]) == 0.0


def test_auc_is_undefined_with_one_outcome():
    assert metrics.auc([0.2, 0.7], [1, 1]) is None


def test_scores_reject_non_probabilities_and_non_binary_outcomes():
    with pytest.raises(ValueError):
        metrics.brier([1.2], [1])
    with pytest.raises(ValueError):
        metrics.log_loss([0.5], [2])
    with pytest.raises(ValueError):
        metrics.brier([], [])


def test_brier_skill_is_zero_for_the_reference_and_positive_when_better():
    assert metrics.brier_skill(0.2, 0.2) == 0
    assert metrics.brier_skill(0.1, 0.2) == pytest.approx(0.5)
