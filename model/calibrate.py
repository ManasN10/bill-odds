"""Calibration (D-55): make a forecast of 30% come true about 30% of the time.

**Per stage.** Each stage model's out-of-fold predictions (the backtest folds' predictions for
sessions the model never saw) are compared with what happened, and one of three maps is chosen
per stage by log loss:
- `none`: keep the model's probability;
- `platt`: a logistic regression on logit(p), p' = σ(a + b·logit p). Two numbers; it can fix a
  forecast that is too confident (b < 1) or shifted (a ≠ 0), but keeps the order and shape;
- `isotonic`: the best non-decreasing step function from p to the observed rate. Flexible, so
  it can fix any monotone distortion, but it needs more data and can overfit small stages.
  Forecasts outside the fitted range are clipped to its ends (`out_of_bounds="clip"`).

**Honest choice: rolling calibration.** To score fold S with a calibrator, the calibrator is
fitted on the out-of-fold predictions of the folds before S only. Fold 2019 has none, so it
stays uncalibrated. The choice per stage is the map with the lowest mean log loss over folds
2020-2025. The production calibrator is then fitted on all seven folds.

**Headline.** A product of calibrated stage probabilities is not automatically calibrated
(the stages' errors can compound), so the headline P(enacted) gets the same treatment: a
`none`/`platt`/`isotonic` choice on the backtests. When a headline map is used, the funnel shown
on a bill's page is reconciled with it (`reconcile_funnel`).

**Clipping.** Every published probability is clipped to [0.005, 0.995]: no forecast for an
open bill should claim certainty.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.isotonic import IsotonicRegression

CLIP = (0.005, 0.995)
KINDS = ("none", "platt", "isotonic")
_EPS = 1e-6


def clip(p: np.ndarray) -> np.ndarray:
    return np.clip(p, *CLIP)


def logit(p: np.ndarray) -> np.ndarray:
    q = np.clip(np.asarray(p, dtype=float), _EPS, 1 - _EPS)
    return np.log(q / (1 - q))


def sigmoid(z: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-z))


@dataclass
class Calibrator:
    """A fitted map from a model probability to a calibrated one."""

    kind: str
    a: float = 0.0
    b: float = 1.0
    iso: IsotonicRegression | None = None

    def apply(self, p: np.ndarray, clipped: bool = True) -> np.ndarray:
        """The calibrated probability, clipped to the published range unless `clipped` is
        False (explanations measure effects before the clip, so a bill at the bound still
        shows what drives it)."""
        p = np.asarray(p, dtype=float)
        if self.kind == "none":
            out = p
        elif self.kind == "platt":
            out = sigmoid(self.a + self.b * logit(p))
        else:
            out = self.iso.predict(p)
        return clip(out) if clipped else out


def fit_platt(p: np.ndarray, y: np.ndarray, iterations: int = 50) -> tuple[float, float]:
    """Maximum-likelihood (a, b) for y ~ Bernoulli(σ(a + b·logit p)) by Newton's method; two
    parameters, so each step solves a 2x2 system."""
    z = logit(p)
    x = np.column_stack([np.ones_like(z), z])
    beta = np.array([0.0, 1.0])
    for _ in range(iterations):
        q = sigmoid(x @ beta)
        grad = x.T @ (y - q)
        hess = (x * (q * (1 - q))[:, None]).T @ x
        step = np.linalg.solve(hess + 1e-9 * np.eye(2), grad)
        beta = beta + step
        if np.abs(step).max() < 1e-10:
            break
    return float(beta[0]), float(beta[1])


def fit(kind: str, p: np.ndarray, y: np.ndarray) -> Calibrator:
    if kind == "none":
        return Calibrator("none")
    if kind == "platt":
        a, b = fit_platt(np.asarray(p, float), np.asarray(y, float))
        return Calibrator("platt", a=a, b=b)
    if kind == "isotonic":
        iso = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
        iso.fit(np.asarray(p, float), np.asarray(y, float))
        return Calibrator("isotonic", iso=iso)
    raise ValueError(f"unknown calibrator {kind}")


def rolling(kind: str, folds: np.ndarray, p: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Each fold's predictions calibrated by a map fitted on the earlier folds only; the first
    fold is left as it is (clipped)."""
    out = np.empty_like(p, dtype=float)
    for fold in np.unique(folds):
        here = folds == fold
        before = folds < fold
        cal = fit(kind, p[before], y[before]) if before.any() else Calibrator("none")
        out[here] = cal.apply(p[here])
    return out


def reconcile_funnel(stage_p: list[float], headline: float) -> list[float]:
    """Make the remaining stage probabilities multiply to the calibrated headline.

    With m remaining stages and r = log(headline / Π p_j), each stage gets p_j·exp(r/m): the
    log-ratio is spread evenly. A stage that would exceed 1 is set to 1, and the rest of the
    ratio is spread over the others, so no stage ever exceeds 1.
    """
    p = [float(x) for x in stage_p]
    if not p:
        return p
    free = list(range(len(p)))
    target = float(np.log(headline))
    while free:
        fixed = sum(np.log(p[i]) for i in range(len(p)) if i not in free)
        share = (target - fixed - sum(np.log(p[i]) for i in free)) / len(free)
        over = [i for i in free if np.log(p[i]) + share > 0]
        if not over:
            for i in free:
                p[i] = float(np.exp(np.log(p[i]) + share))
            break
        for i in over:
            p[i] = 1.0
            free.remove(i)
    return p
