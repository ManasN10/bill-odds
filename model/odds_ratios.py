"""Odds ratios of the logistic stage models, with whole-bill bootstrap intervals (D-55).

    python -m model.odds_ratios --n-boot 200     # writes reports/odds_ratios.md

Each stage's chosen logistic configuration (model/selected_config.json) is refitted on every
backtest session, 2016-2025 (never 2026), with the recency weights it was chosen with.

**Reading an odds ratio.** Features are standardized on the training rows, so exp(coef) is
the factor by which the odds of clearing that stage change when the feature rises by one
standard deviation, holding the others fixed. A category level (one-hot, 0/1) is
standardized too, so its ratio is per standard deviation of the indicator; the sign says which
way the level pushes. The L2 penalty shrinks every coefficient toward 0 (odds ratio 1), so
these are deliberately conservative.

**Intervals.** The rows of one bill (one per day) are not independent, and identical companion
bills usually share a fate, so the bootstrap resamples companion clusters
(`dim_bill.companion_group_id`, D-42; a bill with no companion is its own cluster): each
resample draws clusters with replacement and gives every row of a cluster drawn k times k
times its weight (the same fit as copying those rows k times). The
encoder stays the one fitted on all rows, so every resample's coefficients are on the same
scale. Percentile intervals, 2.5% and 97.5%.
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from pathlib import Path

import duckdb
import numpy as np
import polars as pl

from ingest.build_warehouse import DB_PATH
from model import evaluate as ev
from model import matrix as mx
from model import train as tr
from model.splits import load_splits

REPO_ROOT = Path(__file__).resolve().parents[1]
REPORT = REPO_ROOT / "reports" / "odds_ratios.md"
# Recency weights count back from the test session, as they will for v1.0; no row of it is read.
REFERENCE_YEAR = load_splits().test_session
BOOT_SEED = 20270113
TOP = 15
CORRELATED_NOTE = (
    "**Read correlated features together.** Some features measure nearly the same thing "
    "(`committee_congestion` and `committee_backlog_as_of_d`; `last_vote_margin` and "
    "`min_margin_to_date`; the levels of `subcommittee_recommendation`). The model splits "
    "one effect between them, so one can show a ratio above 1 and its partner below 1. "
    "Interpret such a pair jointly, not one ratio at a time."
)

log = logging.getLogger("model.odds_ratios")


def fit_weighted(x: np.ndarray, y: np.ndarray, w: np.ndarray, C: float) -> np.ndarray:
    est = tr.LogisticRegression(alpha=1 / C, max_iter=5000, tol=1e-6)
    est.fit(x, y, sample_weight=w)
    return np.concatenate([est.coef_[0], est.intercept_])


def stage_odds_ratios(frame: pl.DataFrame, j: int, cfg: tr.LinearConfig, n_boot: int) -> dict:
    rows = mx.stage_rows(frame, j)
    enc = mx.LinearEncoder(tr.features_for(cfg)).fit(rows)
    x = enc.transform(rows)
    y = rows["y"].to_numpy()
    w = mx.row_weights(rows, REFERENCE_YEAR, cfg.half_life)
    point = fit_weighted(x, y, w, cfg.C)
    bills = rows["bill_key"].n_unique()
    clusters, idx = np.unique(rows["cluster"].to_numpy(), return_inverse=True)
    rng = np.random.default_rng(BOOT_SEED + j)
    boots = np.empty((n_boot, point.size))
    t0 = time.time()
    for b in range(n_boot):
        draw = rng.integers(0, clusters.size, clusters.size)
        mult = np.bincount(draw, minlength=clusters.size)
        boots[b] = fit_weighted(x, y, w * mult[idx], cfg.C)
        if b == 0:
            log.info("event=boot_timing stage=%d seconds_per_fit=%.1f", j, time.time() - t0)
    lo, hi = np.percentile(boots, [2.5, 97.5], axis=0)
    return {"columns": list(enc.columns) + ["(intercept)"], "coef": point, "lo": lo, "hi": hi,
            "n_rows": rows.height, "n_bills": int(bills),
            "n_clusters": int(clusters.size)}  # fmt: skip


def render(results: dict[int, dict], selected: dict, n_boot: int) -> str:
    lines = [
        "# Odds ratios of the logistic stage models",
        "",
        "Written by `python -m model.odds_ratios`; do not edit by hand. Each stage's chosen",
        "logistic configuration refitted on 2016-2025 (the 2026 test session is not read).",
        "Odds ratio = exp(coefficient) per one standard deviation of the feature on the",
        "training rows; 95% intervals from a bootstrap over companion clusters of whole bills "
        f"({n_boot} resamples). L2 shrinkage pulls every ratio toward 1.",
        "",
        f"Top {TOP} by |coefficient| per stage. Where the chosen stage model is a blend,",
        "this is its logistic half.",
        "",
        CORRELATED_NOTE,
        "",
    ]
    for j, r in results.items():
        cfg = selected["stages"][str(j)]
        lines += [f"## P{j} ({r['n_bills']:,} bills in {r['n_clusters']:,} clusters, "
                  f"{r['n_rows']:,} bill-days; chosen: "
                  f"{cfg['choice']}; C={cfg['linear']['C']}, half-life "
                  f"{cfg['linear']['half_life'] or 'none'})", "",
                  "| feature | odds ratio | 95% interval |", "|---|---:|---|"]  # fmt: skip
        order = np.argsort(-np.abs(r["coef"][:-1]), kind="stable")[:TOP]
        for i in order:
            lines.append(f"| `{r['columns'][i]}` | {np.exp(r['coef'][i]):.2f} | "
                         f"[{np.exp(r['lo'][i]):.2f}, {np.exp(r['hi'][i]):.2f}] |")  # fmt: skip
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--n-boot", type=int, default=200)
    parser.add_argument("--stage", type=int, action="append")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        frame = tr.load_frame(con).join(ev.bill_attributes(con), on="bill_key", how="left")
    assert frame["session_year"].max() < REFERENCE_YEAR, "the test session must not be read"
    selected = json.loads(tr.SELECTED.read_text())
    results = {}
    for j in args.stage or mx.STAGE_MODELS:
        cfg = tr.config_from_dict(selected["stages"][str(j)]["linear"])
        results[j] = stage_odds_ratios(frame, j, cfg, args.n_boot)
        log.info("event=stage_done stage=%d", j)
    REPORT.write_text(render(results, selected, args.n_boot))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
