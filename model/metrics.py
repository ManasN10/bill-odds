"""Scores for probability forecasts of a yes/no outcome (D-10).

Each takes the forecasts `p` (probabilities) and the outcomes `y` (0 or 1), one per bill.

- **Brier score**: the mean of (p - y)². 0 is perfect; always saying 0.5 scores 0.25. It rewards
  both calibration (when we say 30%, it happens 30% of the time) and resolution (telling bills
  apart). It is the scorecard's headline score.
- **Log loss**: the mean of -log(p) when y = 1 and -log(1 - p) when y = 0. It punishes a
  confident miss far harder than the Brier score does (a 1% forecast for a bill that passes
  costs 4.6), so it is the score that picks the model and the recency half-life (D-06, D-07).
- **AUC**: the chance that a randomly chosen enacted bill got a higher forecast than a randomly
  chosen failed one (ties count half). It measures ranking only and ignores calibration; a
  constant forecast scores exactly 0.5.
- **Brier skill score**: 1 - Brier / Brier of a reference forecast. Above 0 beats the
  reference.

The bootstrap intervals that keep companion bills together, ECE and the reliability diagram
come with the full evaluation (model/evaluate.py).
"""

from __future__ import annotations

import math
from collections.abc import Sequence

# Log loss is infinite for a forecast of exactly 0 or 1 that misses; the clip keeps a bug from
# turning one row into an infinite mean. Smoothed rates never get near it.
_EPS = 1e-15


def _check(p: Sequence[float], y: Sequence[int]) -> None:
    if len(p) != len(y) or not p:
        raise ValueError("need the same, non-zero number of forecasts and outcomes")
    if any(v not in (0, 1) for v in y):
        raise ValueError("outcomes must be 0 or 1")
    if any(not 0.0 <= v <= 1.0 for v in p):
        raise ValueError("forecasts must be probabilities")


def brier(p: Sequence[float], y: Sequence[int]) -> float:
    _check(p, y)
    return sum((pi - yi) ** 2 for pi, yi in zip(p, y, strict=True)) / len(p)


def log_loss(p: Sequence[float], y: Sequence[int]) -> float:
    _check(p, y)
    total = 0.0
    for pi, yi in zip(p, y, strict=True):
        q = min(max(pi, _EPS), 1 - _EPS)
        total -= math.log(q) if yi else math.log(1 - q)
    return total / len(p)


def auc(p: Sequence[float], y: Sequence[int]) -> float | None:
    """Mann-Whitney form: (rank sum of the positives - n1(n1+1)/2) / (n1 n0), with tied
    forecasts given their average rank. None when only one outcome occurs."""
    _check(p, y)
    n1 = sum(y)
    n0 = len(y) - n1
    if n1 == 0 or n0 == 0:
        return None
    order = sorted(range(len(p)), key=lambda i: p[i])
    ranks = [0.0] * len(p)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and p[order[j + 1]] == p[order[i]]:
            j += 1
        average = (i + j) / 2 + 1  # ranks start at 1
        for k in range(i, j + 1):
            ranks[order[k]] = average
        i = j + 1
    positive_ranks = sum(r for r, yi in zip(ranks, y, strict=True) if yi)
    return (positive_ranks - n1 * (n1 + 1) / 2) / (n1 * n0)


def brier_skill(brier_model: float, brier_reference: float) -> float:
    return 1 - brier_model / brier_reference
