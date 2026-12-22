"""Scores for probability forecasts of a yes/no outcome (D-10).

Each takes the forecasts `p` (probabilities) and the outcomes `y` (0 or 1), one per bill (or
per bill-day when scoring a stage model).

- **Brier score**: the mean of (p - y)². 0 is perfect; always saying 0.5 scores 0.25. It rewards
  both calibration (when we say 30%, it happens 30% of the time) and resolution (telling bills
  apart). It is the scorecard's headline score.
- **Murphy decomposition**: Brier = reliability - resolution + uncertainty. Reliability is how
  far each forecast bin's average is from what happened in it (smaller is better); resolution
  is how far the bins' outcomes spread from the overall rate (larger is better); uncertainty is
  ō(1 - ō), fixed by the bills themselves. With forecasts grouped into 10 bins the identity is
  approximate; `murphy` reports the remainder.
- **Log loss**: the mean of -log(p) when y = 1 and -log(1 - p) when y = 0. It punishes a
  confident miss far harder than the Brier score does (a 1% forecast for a bill that passes
  costs 4.6), so it is the score that picks the model and the recency half-life (D-06, D-07).
- **AUC**: the chance that a randomly chosen enacted bill got a higher forecast than a randomly
  chosen failed one (ties count half). It measures ranking only and ignores calibration; a
  constant forecast scores exactly 0.5.
- **ECE** (expected calibration error): the share-weighted average gap |mean forecast - observed
  rate| over 10 equal-width bins. A plain summary of the reliability diagram.
- **Brier skill score**: 1 - Brier / Brier of a reference forecast. Above 0 beats the
  reference.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
from scipy.stats import rankdata

# Log loss is infinite for a forecast of exactly 0 or 1 that misses; the clip keeps a bug from
# turning one row into an infinite mean. Published forecasts are clipped far inside it.
_EPS = 1e-15
N_BINS = 10


def _arrays(p: Sequence[float], y: Sequence[int]) -> tuple[np.ndarray, np.ndarray]:
    p_arr = np.asarray(p, dtype=float)
    y_arr = np.asarray(y, dtype=float)
    if p_arr.shape != y_arr.shape or p_arr.size == 0:
        raise ValueError("need the same, non-zero number of forecasts and outcomes")
    if not np.isin(y_arr, (0.0, 1.0)).all():
        raise ValueError("outcomes must be 0 or 1")
    if not ((p_arr >= 0) & (p_arr <= 1)).all():
        raise ValueError("forecasts must be probabilities")
    return p_arr, y_arr


def _weights(w: Sequence[float] | None, n: int) -> np.ndarray:
    return np.ones(n) if w is None else np.asarray(w, dtype=float)


def brier(p: Sequence[float], y: Sequence[int], w: Sequence[float] | None = None) -> float:
    p_arr, y_arr = _arrays(p, y)
    return float(np.average((p_arr - y_arr) ** 2, weights=_weights(w, p_arr.size)))


def log_loss(p: Sequence[float], y: Sequence[int], w: Sequence[float] | None = None) -> float:
    p_arr, y_arr = _arrays(p, y)
    q = np.clip(p_arr, _EPS, 1 - _EPS)
    losses = -(y_arr * np.log(q) + (1 - y_arr) * np.log(1 - q))
    return float(np.average(losses, weights=_weights(w, p_arr.size)))


def auc(p: Sequence[float], y: Sequence[int]) -> float | None:
    """Mann-Whitney form: (rank sum of the positives - n1(n1+1)/2) / (n1 n0), with tied
    forecasts given their average rank. None when only one outcome occurs."""
    p_arr, y_arr = _arrays(p, y)
    n1 = int(y_arr.sum())
    n0 = y_arr.size - n1
    if n1 == 0 or n0 == 0:
        return None
    ranks = rankdata(p_arr, method="average")
    return float((ranks[y_arr == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def brier_skill(brier_model: float, brier_reference: float) -> float:
    return 1 - brier_model / brier_reference


def _bin_index(p: np.ndarray, n_bins: int = N_BINS) -> np.ndarray:
    """Equal-width bins on [0, 1]; a forecast of exactly 1 goes in the top bin."""
    return np.minimum((p * n_bins).astype(int), n_bins - 1)


def wilson(k: float, n: float, z: float = 1.959964) -> tuple[float, float]:
    """Wilson 95% interval for a proportion k/n: unlike the plain p ± 1.96 se it stays inside
    [0, 1] and behaves for small bins."""
    if n == 0:
        return (math.nan, math.nan)
    phat = k / n
    denom = 1 + z * z / n
    centre = (phat + z * z / (2 * n)) / denom
    half = z * math.sqrt(phat * (1 - phat) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def reliability(p: Sequence[float], y: Sequence[int], n_bins: int = N_BINS) -> list[dict]:
    """Reliability-diagram coordinates: per non-empty bin, its count, mean forecast, observed
    rate and the Wilson interval of that rate."""
    p_arr, y_arr = _arrays(p, y)
    idx = _bin_index(p_arr, n_bins)
    out = []
    for b in range(n_bins):
        mask = idx == b
        n = int(mask.sum())
        if n == 0:
            continue
        k = float(y_arr[mask].sum())
        lo, hi = wilson(k, n)
        out.append({
            "bin_lo": b / n_bins, "bin_hi": (b + 1) / n_bins, "n": n,
            "mean_p": float(p_arr[mask].mean()), "observed": k / n,
            "wilson_lo": lo, "wilson_hi": hi,
        })  # fmt: skip
    return out


def ece(p: Sequence[float], y: Sequence[int], n_bins: int = N_BINS) -> float:
    rows = reliability(p, y, n_bins)
    total = sum(r["n"] for r in rows)
    return sum(r["n"] / total * abs(r["mean_p"] - r["observed"]) for r in rows)


def murphy(p: Sequence[float], y: Sequence[int], n_bins: int = N_BINS) -> dict[str, float]:
    """Brier = reliability - resolution + uncertainty (+ a remainder from binning)."""
    p_arr, y_arr = _arrays(p, y)
    rows = reliability(p_arr, y_arr, n_bins)
    n = p_arr.size
    obar = float(y_arr.mean())
    rel = sum(r["n"] / n * (r["mean_p"] - r["observed"]) ** 2 for r in rows)
    res = sum(r["n"] / n * (r["observed"] - obar) ** 2 for r in rows)
    unc = obar * (1 - obar)
    b = brier(p_arr, y_arr)
    return {"brier": b, "reliability": rel, "resolution": res, "uncertainty": unc,
            "remainder": b - (rel - res + unc)}  # fmt: skip
