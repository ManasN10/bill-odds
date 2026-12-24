"""Backtest evaluation (D-55): how good would the forecasts have been, fold by fold?

    python -m model.evaluate --backtest
    python -m model.evaluate --rehearse                          # the test's path on 2025
    python -m model.evaluate --run-test --confirm-one-time-test  # once, 2026 (D-06)

For each fold 2019-2025 and each checkpoint (D-10, D-54), only bills still open at that
checkpoint are scored, each once, on whether it was enacted. The one-time 2026 test reuses the
same per-fold functions (see "The one-time test" below).

**The forecast.** For a bill at stage k on day d, P(enacted) = Π_{j>k} cal_j(p_j), each p_j the
stage model chosen in `model/selected_config.json`, fitted on the sessions before the fold. The
stage calibrators (and a headline calibrator, if chosen) are fitted on earlier folds only
(model/calibrate.py), so nothing about the fold's own outcomes enters its forecasts.

**What it is compared with:**
- `staged`: the chosen, calibrated model above (the one that would be published);
- `staged_linear` and `staged_tree`: the products of the best logistic and the best LightGBM
  stage models, uncalibrated, to show what each model type does alone;
- `direct_lr`: one logistic regression on P(enacted) from all rows, a sanity benchmark;
- B1, B2, B3: the baselines (model/baselines.py), fitted per fold and checkpoint.

**Uncertainty.** A bill's days are not independent observations, and identical House and Senate
companions usually share a fate, so every interval comes from a bootstrap over companion
clusters (`dim_bill.companion_group_id`, D-42; a bill with no companion is its own cluster):
1,000 resamples, fixed seed. Each resample draws clusters with replacement and repeats each
bill as often as its cluster was drawn. Each model and baseline is scored on the same
resamples, so differences (staged - B3) get paired intervals. Means over folds resample each
fold independently and average.

**Selection optimism.** The configuration was chosen on these same seven folds (D-55), so
these scores are somewhat optimistic; the baselines were not tuned. The one-time 2026 test
(D-06) is the unbiased estimate.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import logging
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import numpy as np
import polars as pl
import yaml

from ingest.build_warehouse import DB_PATH
from model import baselines, metrics
from model import calibrate as cal
from model import matrix as mx
from model import train as tr
from model.splits import (
    CHECKPOINTS,
    SPLITS_YAML,
    Fold,
    TestSessionError,
    backtest_folds,
    fold_frame,
    load_splits,
    one_time_test_fold,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
REPORT_DIR = REPO_ROOT / "reports" / "backtest"
POLITICAL_CONTEXT = REPO_ROOT / "config" / "political_context.yaml"
PREDICTIONS = tr.WORK_DIR / "predictions.parquet"
N_BOOT = 1000
BOOT_SEED = 20270113
FIRST_FOLD = 2019
MODELS = ("staged", "staged_linear", "staged_tree", "direct_lr", "B1", "B2", "B3")
GROUPS = ("is_senate_bill", "patron_party", "patron_is_majority", "is_carryover", "is_prefiled")
CITL_FLAG = 0.05  # calibration-in-the-large off by more than 5 points is flagged

log = logging.getLogger("model.evaluate")


# ---------------------------------------------------------------------------------------------
# Stage predictions and calibration


def load_selected() -> dict:
    return json.loads(tr.SELECTED.read_text())


def stage_predictions(frame: pl.DataFrame, selected: dict) -> pl.DataFrame:
    """Long table (fold, bill_key, snapshot_date, stage, p_linear, p_tree, p): the out-of-fold
    predictions of the best linear and tree models and of the chosen one per stage."""
    return _stage_table(frame, selected, lambda j, cfg: tr.oof_predictions(frame, j, cfg))


def fold_stage_predictions(frame: pl.DataFrame, fold: Fold, selected: dict) -> pl.DataFrame:
    """The same table for one fold, every stage model fitted afresh on the fold's training
    sessions by `tr.score_fold`, the function that made the cached out-of-fold predictions.
    The one-time test and its rehearsal use this; nothing is read from a cache."""

    def fit_predict(j: int, cfg: tr.Config) -> pl.DataFrame:
        _, preds = tr.score_fold(frame, fold, j, cfg)
        return preds.with_columns(pl.lit(fold.target_year).alias("fold"), pl.lit(j).alias("stage"))

    return _stage_table(frame, selected, fit_predict)


def _stage_table(frame: pl.DataFrame, selected: dict, predict) -> pl.DataFrame:
    parts = []
    for j in mx.STAGE_MODELS:
        spec = selected["stages"][str(j)]
        cols = {}
        for kind in ("linear", "tree"):
            if spec[kind] is not None:
                cfg = tr.config_from_dict(spec[kind])
                cols[kind] = predict(j, cfg).rename({"p": f"p_{kind}"})
        df = cols["linear"]
        if "tree" in cols:
            df = df.join(cols["tree"].select("bill_key", "snapshot_date", "p_tree"),
                         on=["bill_key", "snapshot_date"])  # fmt: skip
        else:
            df = df.with_columns(pl.lit(None, pl.Float64).alias("p_tree"))
        choice = spec["choice"]
        if choice == "blend":
            p = tr.blend(df["p_linear"].to_numpy(), df["p_tree"].to_numpy())
        else:
            p = df[f"p_{choice}"].to_numpy()
        parts.append(df.with_columns(pl.Series("p", p), pl.lit(j).alias("stage")))
    out = pl.concat(parts, how="diagonal_relaxed")
    labels = frame.select("bill_key", "snapshot_date", "final_stage")
    return out.join(labels, on=["bill_key", "snapshot_date"])


def _rolling_fit_apply(
    kind: str, folds: np.ndarray, p: np.ndarray, y: np.ndarray, fit_mask: np.ndarray
) -> np.ndarray:
    """Calibrate each fold with a map fitted on the earlier folds' rows in `fit_mask`."""
    out = np.empty_like(p)
    for fold in np.unique(folds):
        here = folds == fold
        train = fit_mask & (folds < fold)
        c = cal.fit(kind, p[train], y[train]) if train.any() else cal.Calibrator("none")
        out[here] = c.apply(p[here])
    return out


def calibrate_stages(
    stage: pl.DataFrame, kinds: dict[str, str] | None = None
) -> tuple[pl.DataFrame, dict]:
    """Choose each stage's calibrator by mean fold log loss over folds after the first
    (rolling), and add `p_cal`. Returns the table and the scores behind each choice. With
    `kinds` (stage -> kind, as stored by the backtest), use those maps instead of choosing."""
    parts, report = [], {}
    for j in mx.STAGE_MODELS:
        s = stage.filter(pl.col("stage") == j).sort("fold", "bill_key", "snapshot_date")
        folds = s["fold"].to_numpy()
        p = s["p"].to_numpy()
        covered = (s["final_stage"] >= j - 1).to_numpy()
        y = (s["final_stage"] >= j).cast(pl.Int8).to_numpy().astype(float)
        scores, outs = {}, {}
        for kind in cal.KINDS:
            outs[kind] = _rolling_fit_apply(kind, folds, p, y, covered)
            per_fold = [
                metrics.log_loss(outs[kind][covered & (folds == f)], y[covered & (folds == f)])
                for f in np.unique(folds) if f > FIRST_FOLD
            ]  # fmt: skip
            scores[kind] = float(np.mean(per_fold))
        pick = min(cal.KINDS, key=lambda k: (scores[k], cal.KINDS.index(k)))
        if kinds is not None:
            pick = kinds[str(j)]
        report[str(j)] = {"choice": pick, "mean_log_loss_2020_2025": scores}
        parts.append(s.with_columns(pl.Series("p_cal", outs[pick])))
    return pl.concat(parts), report


def headline(stage: pl.DataFrame, frame: pl.DataFrame, column: str) -> pl.DataFrame:
    """P(enacted) per target-session row: the product of `column` over the stages above the
    row's current stage."""
    wide = stage.pivot(on="stage", index=["fold", "bill_key", "snapshot_date"], values=column)
    wide = wide.rename({str(j): f"s{j}" for j in mx.STAGE_MODELS if str(j) in wide.columns})
    rows = frame.join(wide, on=["bill_key", "snapshot_date"])
    prod = pl.lit(1.0)
    for j in mx.STAGE_MODELS:
        prod = prod * pl.when(pl.col("current_stage") < j).then(pl.col(f"s{j}")).otherwise(1.0)
    return rows.with_columns(prod.alias("p_headline"))


def calibrate_headline(rows: pl.DataFrame, kind: str | None = None) -> tuple[np.ndarray, dict]:
    """Rolling headline calibrator fitted on all earlier-fold bill-days; chosen by mean log loss
    over the checkpoint rows of folds after the first. With `kind` (as stored by the backtest),
    use that map instead of choosing; the scores are still reported."""
    folds = rows["fold"].to_numpy()
    p = rows["p_headline"].to_numpy()
    y = rows["enacted"].to_numpy().astype(float)
    flags = [f"is_{c}" for c in CHECKPOINTS]
    at_cp = rows.select(pl.any_horizontal(flags)).to_series().to_numpy()
    scores, outs = {}, {}
    for k in cal.KINDS:
        outs[k] = _rolling_fit_apply(k, folds, p, y, np.ones_like(at_cp, dtype=bool))
        per_fold = [
            metrics.log_loss(outs[k][at_cp & (folds == f)], y[at_cp & (folds == f)])
            for f in np.unique(folds) if f > FIRST_FOLD
        ]  # fmt: skip
        scores[k] = float(np.mean(per_fold))
    pick = min(cal.KINDS, key=lambda c: (scores[c], cal.KINDS.index(c)))
    if kind is not None:
        pick = kind
    return outs[pick], {"choice": pick, "mean_log_loss_2020_2025": scores}


# ---------------------------------------------------------------------------------------------
# Comparison models


def direct_lr(frame: pl.DataFrame, cfg: tr.LinearConfig, folds: list[Fold]) -> pl.DataFrame:
    """One logistic regression on P(enacted) over all rows, per fold (sanity benchmark)."""
    feats = tr.features_for(cfg)
    parts = []
    for fold in folds:
        train = frame.filter(pl.col("session_year").is_in(fold.train_years))
        target = frame.filter(pl.col("session_year") == fold.target_year)
        enc = mx.LinearEncoder(feats).fit(train)
        w = mx.row_weights(train, fold.target_year, cfg.half_life)
        est = tr.LogisticRegression(alpha=1 / cfg.C, max_iter=5000, tol=1e-6)
        est.fit(enc.transform(train), train["enacted"].to_numpy(), sample_weight=w)
        p = est.predict_proba(enc.transform(target))[:, 1]
        parts.append(target.select("bill_key", "snapshot_date").with_columns(
            pl.Series("p_direct", p)))  # fmt: skip
    return pl.concat(parts)


def baseline_predictions(frame: pl.DataFrame, folds: list[Fold]) -> pl.DataFrame:
    """B1-B3 at each checkpoint row of each fold, fitted on the fold's training sessions."""
    parts = []
    for fold in folds:
        train = frame.filter(pl.col("session_year").is_in(fold.train_years))
        target = frame.filter(pl.col("session_year") == fold.target_year)
        for checkpoint in CHECKPOINTS:
            rows = target.filter(pl.col(f"is_{checkpoint}"))
            out = rows.select("bill_key", "snapshot_date")
            for b in baselines.BASELINES:
                p = baselines.predict(b, train, rows, checkpoint)["p"]
                out = out.with_columns(p.alias(f"p_{b.name}"))
            parts.append(out.with_columns(pl.lit(checkpoint).alias("checkpoint")))
    return pl.concat(parts)


def add_comparisons(
    rows: pl.DataFrame,
    stage: pl.DataFrame,
    target: pl.DataFrame,
    frame: pl.DataFrame,
    selected: dict,
    folds: list[Fold],
) -> pl.DataFrame:
    """Add the comparison forecasts to the headline rows: each model type's uncalibrated
    product alone, and the direct logistic regression (fitted per fold)."""  # fmt: skip
    for kind in ("linear", "tree"):
        if stage[f"p_{kind}"].null_count() == 0:
            alone = headline(stage, target, f"p_{kind}").select(
                "bill_key", "snapshot_date", pl.col("p_headline").alias(f"p_staged_{kind}")
            )
            rows = rows.join(alone, on=["bill_key", "snapshot_date"], how="left")
        else:
            rows = rows.with_columns(pl.lit(None, pl.Float64).alias(f"p_staged_{kind}"))
    best_lr = tr.config_from_dict(selected["stages"]["1"]["linear"])
    cfg = tr.LinearConfig(C=best_lr.C, half_life=best_lr.half_life)
    rows = rows.join(direct_lr(frame, cfg, folds), on=["bill_key", "snapshot_date"], how="left")
    return rows.rename({"p_direct": "p_direct_lr"})


def checkpoint_seed(target_year: int, k: int) -> int:
    """The bootstrap seed of one fold's checkpoint k: fixed by the fold's year, so a fold is
    resampled the same way whether it is scored with the others or alone."""
    return BOOT_SEED + 100 * (target_year - FIRST_FOLD) + k


def score_fold_checkpoints(
    rows: pl.DataFrame, base: pl.DataFrame, fold: Fold
) -> tuple[dict, dict, list[pl.DataFrame]]:
    """One fold's scores at every checkpoint: the fold's metrics (the content of
    `reports/backtest/{fold}/metrics.json`), the bootstrap replicates for pooling, and the
    scored checkpoint rows."""  # fmt: skip
    data = {"fold": fold.target_year, "label_source": fold.label_source, "checkpoints": {}}
    reps_by_checkpoint, scored_parts = {}, []
    for k, checkpoint in enumerate(CHECKPOINTS):
        t = rows.filter((pl.col("fold") == fold.target_year) & pl.col(f"is_{checkpoint}"))
        t = t.join(base.filter(pl.col("checkpoint") == checkpoint),
                   on=["bill_key", "snapshot_date"])  # fmt: skip
        missing = [m for m in MODELS if t[f"p_{m}"].null_count()]
        if missing:
            raise ValueError(f"{fold.target_year} {checkpoint}: no forecasts from {missing}")
        score, reps = score_checkpoint(t, checkpoint_seed(fold.target_year, k))
        data["checkpoints"][checkpoint] = score
        reps_by_checkpoint[checkpoint] = reps
        scored_parts.append(t.with_columns(pl.lit(checkpoint).alias("checkpoint")))
    return data, reps_by_checkpoint, scored_parts


# ---------------------------------------------------------------------------------------------
# Scores with bootstrap intervals


def _boot_indices(clusters: np.ndarray, seed: int) -> list[np.ndarray]:
    """N_BOOT resamples of row indices: draw clusters with replacement, then repeat every row
    as many times as its cluster was drawn (so companions stay together)."""
    _, inv = np.unique(clusters, return_inverse=True)
    n_clusters = int(inv.max()) + 1
    rng = np.random.default_rng(seed)
    rows = np.arange(len(clusters))
    out = []
    for _ in range(N_BOOT):
        times = np.bincount(rng.integers(0, n_clusters, n_clusters), minlength=n_clusters)
        out.append(np.repeat(rows, times[inv]))
    return out


def _boot_brier(p, y, idx):
    return np.array([((p[ix] - y[ix]) ** 2).mean() for ix in idx])


def _boot_log_loss(p, y, idx):
    return np.array([metrics.log_loss(p[ix], y[ix]) for ix in idx])


def _boot_auc(p, y, idx):
    out = np.full(len(idx), np.nan)
    for b, ix in enumerate(idx):
        a = metrics.auc(p[ix], y[ix])
        out[b] = np.nan if a is None else a
    return out


def _boot_ece(p, y, idx):
    return np.array([metrics.ece(p[ix], y[ix]) for ix in idx])


BOOT = {"brier": _boot_brier, "log_loss": _boot_log_loss, "auc": _boot_auc, "ece": _boot_ece}


def _ci(samples: np.ndarray) -> list[float]:
    return [float(np.nanpercentile(samples, 2.5)), float(np.nanpercentile(samples, 97.5))]


def score_checkpoint(
    table: pl.DataFrame, seed: int, models: tuple[str, ...] = MODELS
) -> tuple[dict, dict]:
    """Scores of every model on one fold's checkpoint rows (one row per open bill), with
    bootstrap replicates kept for pooling across folds. `models` must include B1-B3; the live
    scorecard (`model/scorecard.py`) grades the published forecast and the baselines only."""
    if table["bill_key"].n_unique() != table.height:
        raise ValueError("a checkpoint table must hold one row per bill")
    y = table["enacted"].to_numpy().astype(float)
    clusters = (table["cluster"] if "cluster" in table.columns else table["bill_key"]).to_numpy()
    idx = _boot_indices(clusters, seed)
    out = {"n_bills": int(table["bill_key"].n_unique()), "n_rows": table.height,
           "n_clusters": int(np.unique(clusters).size),
           "base_rate": float(y.mean()), "models": {}}  # fmt: skip
    reps: dict[str, dict[str, np.ndarray]] = {}
    for m in models:
        p = table[f"p_{m}"].to_numpy()
        res = {"brier": metrics.brier(p, y), "log_loss": metrics.log_loss(p, y),
               "auc": metrics.auc(p, y), "ece": metrics.ece(p, y),
               "murphy": metrics.murphy(p, y), "reliability": metrics.reliability(p, y),
               "mean_p": float(p.mean())}  # fmt: skip
        reps[m] = {k: f(p, y, idx) for k, f in BOOT.items()}
        for k in BOOT:
            res[f"{k}_ci"] = _ci(reps[m][k])
        out["models"][m] = res
    for m in models:
        res = out["models"][m]
        for ref in ("B1", "B2", "B3"):
            res[f"bss_{ref}"] = metrics.brier_skill(res["brier"], out["models"][ref]["brier"])
            res[f"bss_{ref}_ci"] = _ci(1 - reps[m]["brier"] / reps[ref]["brier"])
        res["brier_minus_B3_ci"] = _ci(reps[m]["brier"] - reps["B3"]["brier"])
        res["log_loss_minus_B3_ci"] = _ci(reps[m]["log_loss"] - reps["B3"]["log_loss"])
    return out, reps


def pooled(fold_reps: list[dict], fold_scores: list[dict]) -> dict:
    """Means over folds with intervals: each replicate averages the folds' replicates."""
    out = {}
    for m in MODELS:
        res = {}
        for k in BOOT:
            res[k] = float(np.mean([s["models"][m][k] for s in fold_scores
                                    if s["models"][m][k] is not None]))  # fmt: skip
            res[f"{k}_ci"] = _ci(np.nanmean([r[m][k] for r in fold_reps], axis=0))
        for ref in ("B1", "B2", "B3"):
            res[f"bss_{ref}"] = float(np.mean([s["models"][m][f"bss_{ref}"] for s in fold_scores]))
            res[f"bss_{ref}_ci"] = _ci(np.mean(
                [1 - r[m]["brier"] / r[ref]["brier"] for r in fold_reps], axis=0))  # fmt: skip
        res["brier_minus_B3_ci"] = _ci(np.mean(
            [r[m]["brier"] - r["B3"]["brier"] for r in fold_reps], axis=0))  # fmt: skip
        res["log_loss_minus_B3_ci"] = _ci(np.mean(
            [r[m]["log_loss"] - r["B3"]["log_loss"] for r in fold_reps], axis=0))  # fmt: skip
        res["n_bills"] = int(sum(s["n_bills"] for s in fold_scores))
        res["n_rows"] = int(sum(s["n_rows"] for s in fold_scores))
        res["n_clusters"] = int(sum(s["n_clusters"] for s in fold_scores))
        out[m] = res
    return out


# ---------------------------------------------------------------------------------------------
# Stage-level scores, breakdowns, secondary targets, sensitivity


def stage_level(rows: pl.DataFrame) -> list[dict]:
    """P(reach M1) and P(reach M2) for bills below that milestone at filing and at launch,
    scored per fold; these resolve by crossover, so the interim scorecard uses them."""
    out = []
    for checkpoint in ("at_filing", "launch"):
        for milestone in (1, 2):
            part = rows.filter(pl.col(f"is_{checkpoint}") & (pl.col("current_stage") < milestone))
            prod = pl.lit(1.0)
            for j in range(1, milestone + 1):
                prod = prod * pl.when(pl.col("current_stage") < j).then(pl.col(f"s{j}")).otherwise(
                    1.0
                )
            part = part.with_columns(prod.alias("p_m"))
            for (fold,), f in part.group_by("fold", maintain_order=True):
                y = (f["final_stage"] >= milestone).cast(pl.Int8).to_numpy()
                p = f["p_m"].to_numpy()
                out.append({"checkpoint": checkpoint, "milestone": f"M{milestone}",
                            "fold": int(fold), "n_bills": f.height, "base_rate": float(y.mean()),
                            "brier": metrics.brier(p, y), "log_loss": metrics.log_loss(p, y),
                            "auc": metrics.auc(p, y), "ece": metrics.ece(p, y)})  # fmt: skip
    return sorted(out, key=lambda r: (r["checkpoint"], r["milestone"], r["fold"]))


def breakdowns(scored: pl.DataFrame) -> list[dict]:
    """Calibration-in-the-large (mean forecast - observed rate) of the staged model per group,
    pooled over folds, per checkpoint. A gap over 5 points is flagged."""
    out = []
    for checkpoint in CHECKPOINTS:
        part = scored.filter(pl.col("checkpoint") == checkpoint)
        for g in GROUPS:
            agg = part.group_by(g).agg(
                pl.len().alias("n_bills"), pl.col("p_staged").mean().alias("mean_p"),
                pl.col("enacted").mean().alias("observed"),
            ).sort(g)  # fmt: skip
            for row in agg.iter_rows(named=True):
                gap = row["mean_p"] - row["observed"]
                sub = part.filter(pl.col(g) == row[g])
                out.append({"checkpoint": checkpoint, "group": g, "value": str(row[g]),
                            "n_bills": row["n_bills"], "mean_p": row["mean_p"],
                            "observed": row["observed"], "citl": gap,
                            "brier": metrics.brier(sub["p_staged"].to_numpy(),
                                                   sub["enacted"].to_numpy()),
                            "flag": abs(gap) > CITL_FLAG})  # fmt: skip
    return out


FOLD_GROUPS = ("patron_party", "patron_is_majority")


def breakdowns_by_fold(
    scored: pl.DataFrame, checkpoints: tuple[str, ...] = ("at_filing", "launch", "crossover_eve")
) -> list[dict]:
    """Calibration-in-the-large per fold for the political groups, staged model and B3: a
    pooled gap can hide one bad year (a regime change) or opposite errors that cancel. The
    backtest reports three checkpoints; the one-time test reports all four (D-06)."""
    out = []
    for checkpoint in checkpoints:
        part = scored.filter(pl.col("checkpoint") == checkpoint)
        for g in FOLD_GROUPS:
            agg = part.group_by("fold", g).agg(
                pl.len().alias("n_bills"), pl.col("enacted").mean().alias("observed"),
                (pl.col("p_staged").mean() - pl.col("enacted").mean()).alias("citl_staged"),
                (pl.col("p_B3").mean() - pl.col("enacted").mean()).alias("citl_B3"),
            ).sort("fold", g)  # fmt: skip
            for row in agg.iter_rows(named=True):
                out.append({"checkpoint": checkpoint, "group": g, "value": str(row[g]),
                            "fold": row["fold"], "n_bills": row["n_bills"],
                            "observed": row["observed"], "citl_staged": row["citl_staged"],
                            "citl_B3": row["citl_B3"]})  # fmt: skip
    return out


def secondary(scored: pl.DataFrame) -> list[dict]:
    """The staged model and B3 on `policy_enacted`, and on `enacted` without incorporated bills
    (a sensitivity view: incorporation is known only afterwards, D-01). Mean over folds."""
    out = []
    views = {
        "policy_enacted": (scored, "policy_enacted"),
        "excluding_incorporated": (scored.filter(pl.col("terminal_class") != "incorporated"),
                                   "enacted"),
    }  # fmt: skip
    for view, (data, target) in views.items():
        for checkpoint in CHECKPOINTS:
            part = data.filter(pl.col("checkpoint") == checkpoint)
            for m in ("staged", "B3"):
                per_fold = []
                for (_,), f in part.group_by("fold", maintain_order=True):
                    y, p = f[target].to_numpy(), f[f"p_{m}"].to_numpy()
                    per_fold.append((metrics.brier(p, y), metrics.log_loss(p, y), f.height))
                out.append({"view": view, "checkpoint": checkpoint, "model": m,
                            "brier": float(np.mean([x[0] for x in per_fold])),
                            "log_loss": float(np.mean([x[1] for x in per_fold])),
                            "n_bills": int(sum(x[2] for x in per_fold))})  # fmt: skip
    return out


def lis_only(frame: pl.DataFrame, selected: dict, stage: pl.DataFrame) -> list[dict]:
    """D-05 sensitivity: for folds 2024 and 2025, the chosen stage models trained on LIS
    sessions only (2023 onward) against the same models trained on the full history. Both
    uncalibrated, so the comparison is of the training data alone. Not used for selection.

    A LightGBM stage cannot stop early on an inner split with one training session (fold 2024
    trains on 2023 alone), so it reuses the number of trees of the full-history fit."""
    out = []
    for target, years in ((2024, (2023,)), (2025, (2023, 2024))):
        fold = Fold(target, years, "LIS")
        full = stage.filter(pl.col("fold") == target)
        lis_parts = []
        for j in mx.STAGE_MODELS:
            spec = selected["stages"][str(j)]
            train = frame.filter(pl.col("session_year").is_in(fold.train_years))
            tgt = frame.filter((pl.col("session_year") == target) & (pl.col("current_stage") < j))
            preds = {}
            for kind in ("linear", "tree"):
                if spec[kind] is None or (spec["choice"] not in (kind, "blend")):
                    continue
                cfg = tr.config_from_dict(spec[kind])
                n_trees = None
                if kind == "tree" and len(years) == 1:
                    ref = tr.fit_stage(frame.filter(pl.col("session_year") < target), j, cfg,
                                       target, tr.features_for(cfg))  # fmt: skip
                    n_trees = ref.n_trees
                model = tr.fit_stage(train, j, cfg, target, tr.features_for(cfg), n_trees=n_trees)
                preds[kind] = model.predict(tgt)
            p = (tr.blend(preds["linear"], preds["tree"]) if spec["choice"] == "blend"
                 else preds[spec["choice"]])  # fmt: skip
            lis_parts.append(
                tgt.select("bill_key", "snapshot_date").with_columns(
                    pl.Series("p", p), pl.lit(j).alias("stage"), pl.lit(target).alias("fold")
                )
            )
        lis = pl.concat(lis_parts)
        target_rows = frame.filter(pl.col("session_year") == target)
        for name, st in (("full_history", full), ("lis_only", lis)):
            rows = headline(st, target_rows, "p")
            for checkpoint in CHECKPOINTS:
                part = rows.filter(pl.col(f"is_{checkpoint}"))
                y, p = part["enacted"].to_numpy(), part["p_headline"].to_numpy()
                out.append({
                    "fold": target, "training": name, "checkpoint": checkpoint,
                    "n_bills": part.height, "brier": metrics.brier(p, y),
                    "log_loss": metrics.log_loss(p, y), "auc": metrics.auc(p, y),
                })  # fmt: skip
    return out


# ---------------------------------------------------------------------------------------------
# Reports


def verdict_text(pooled_scores: dict) -> str:
    """The headline claim against B3. It is about the mean over the seven folds, and says so:
    a mean can beat B3 while single folds lose (see `folds_losing_to_b3`)."""
    wins, rest = [], []
    for checkpoint in CHECKPOINTS:
        s = pooled_scores[checkpoint]["staged"]
        clear = s["log_loss_minus_B3_ci"][1] < 0 and s["brier_minus_B3_ci"][1] < 0
        (wins if clear else rest).append(checkpoint)
    if not rest:
        head = "**On average over the seven folds, the staged model beats B3 at every checkpoint**"
    elif wins:
        head = (f"**On average over the seven folds, the staged model clearly beats B3 only at "
                f"{', '.join(wins)}**")  # fmt: skip
    else:
        head = ("**On average over the seven folds, the staged model does not clearly beat B3 at "
                "any checkpoint**")  # fmt: skip
    s, b3 = pooled_scores["at_filing"]["staged"], pooled_scores["at_filing"]["B3"]
    return (
        f"{head} (beating means both differences' intervals are below 0). At filing: mean log loss "
        f"{s['log_loss']:.4f} vs {b3['log_loss']:.4f}, difference interval "
        f"{_ci_s(s['log_loss_minus_B3_ci'])}; Brier {s['brier']:.4f} vs {b3['brier']:.4f}, "
        f"interval {_ci_s(s['brier_minus_B3_ci'])}."
    )


def miscalibrated_bins(bins: list[dict]) -> list[dict]:
    """Reliability bins whose mean forecast lies outside the Wilson interval of the observed
    rate: the forecasts in that range were too high or too low by more than chance explains."""
    return [b for b in bins if not b["wilson_lo"] <= b["mean_p"] <= b["wilson_hi"]]


def unified_government_folds() -> list[str]:
    """Backtest folds held under unified government (one party holds the governorship and both
    chambers), from config/political_context.yaml. 2027 is such a session."""
    sessions = yaml.safe_load(POLITICAL_CONTEXT.read_text())["sessions"]
    return [str(f.target_year) for f in backtest_folds()
            if sessions[f.target_year]["unified_government"]]  # fmt: skip


def folds_losing_to_b3(folds: dict) -> dict[str, list[tuple[str, float, float]]]:
    """Per checkpoint, the folds where the staged model's Brier is worse than B3's, with both
    scores. The mean over folds hides these; the model card names them (D-55)."""
    out: dict[str, list[tuple[str, float, float]]] = {}
    for checkpoint in CHECKPOINTS:
        out[checkpoint] = []
        for fold, data in sorted(folds.items()):
            m = data["checkpoints"][checkpoint]["models"]
            if m["staged"]["brier"] > m["B3"]["brier"]:
                out[checkpoint].append((fold, m["staged"]["brier"], m["B3"]["brier"]))
    return out


def _f(v, d: int = 4) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "-"
    return f"{v:.{d}f}"


def _ci_s(ci, d: int = 4) -> str:
    return f"[{_f(ci[0], d)}, {_f(ci[1], d)}]"


def reliability_svg(bins: list[dict], title: str) -> str:
    """A small reliability diagram: mean forecast (x) against observed rate (y) per bin, with
    Wilson intervals; the diagonal is perfect calibration."""
    w = h = 320
    pad = 40

    def x(v):
        return pad + v * (w - 2 * pad)

    def y(v):
        return h - pad - v * (h - 2 * pad)

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
             f'viewBox="0 0 {w} {h}" font-family="sans-serif" font-size="11">',
             f'<title>{title}</title>',
             f'<rect x="{pad}" y="{pad}" width="{w - 2 * pad}" height="{h - 2 * pad}" '
             'fill="none" stroke="#999"/>',
             f'<line x1="{x(0)}" y1="{y(0)}" x2="{x(1)}" y2="{y(1)}" stroke="#bbb" '
             'stroke-dasharray="4 3"/>',
             f'<text x="{w / 2}" y="{h - 8}" text-anchor="middle">mean forecast</text>',
             f'<text x="12" y="{h / 2}" transform="rotate(-90 12 {h / 2})" '
             'text-anchor="middle">observed rate</text>',
             f'<text x="{w / 2}" y="20" text-anchor="middle">{title}</text>']  # fmt: skip
    for b in bins:
        cx, cy = x(b["mean_p"]), y(b["observed"])
        parts.append(f'<line x1="{cx:.1f}" y1="{y(b["wilson_lo"]):.1f}" x2="{cx:.1f}" '
                     f'y2="{y(b["wilson_hi"]):.1f}" stroke="#555"/>')  # fmt: skip
        r = 2 + 6 * min(1.0, (b["n"] / 2000) ** 0.5)
        parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="#336"/>')
    for t in (0, 0.5, 1):
        parts.append(f'<text x="{x(t)}" y="{h - pad + 14}" text-anchor="middle">{t}</text>')
        parts.append(f'<text x="{pad - 6}" y="{y(t) + 4}" text-anchor="end">{t}</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


RESULT = tr.WORK_DIR / "backtest_result.json"


def write_reports(result: dict) -> None:
    """The fold metrics, reliability diagrams and summary. The whole result is also kept in
    data/_local so the summary can be rendered again without rescoring (`--render`). Only a
    backtest result is accepted: its folds must be exactly the backtest folds, so a result
    holding the 2026 test session can never be rendered as "folds 2019-2025"."""
    expected = [str(f.target_year) for f in backtest_folds()]
    if sorted(result["folds"]) != expected:
        raise ValueError(f"not a backtest result: folds {sorted(result['folds'])}, "
                         f"expected {expected}")  # fmt: skip
    _write(RESULT, json.dumps(result, indent=1, sort_keys=True, default=str))
    for fold, data in result["folds"].items():
        _write(REPORT_DIR / fold / "metrics.json", json.dumps(data, indent=1, sort_keys=True))
    for checkpoint in CHECKPOINTS:
        bins = result["pooled_reliability"][checkpoint]
        _write(REPORT_DIR / f"reliability_{checkpoint}.svg",
               reliability_svg(bins, f"Staged model, {checkpoint}, folds 2019-2025"))  # fmt: skip
    _write(REPORT_DIR / "summary.md", render_summary(result))


def render_summary(r: dict) -> str:
    sel, calib = r["selected"], r["calibration"]
    L = ["# Backtest summary", "",
         "Written by `python -m model.evaluate --backtest`; do not edit by hand.", "",
         "Rolling-origin folds 2019-2025: each fold is fitted on the sessions before it and",
         "scored on its own session, at four checkpoints, counting each bill still open there",
         "once (D-06, D-10, D-54). **Folds 2019-2022 are scored on LegiScan-sourced labels**,",
         "2023-2025 on LIS labels (D-05). No 2026 row is read here: the one-time test is",
         "reported once, in `reports/test_2026/`.",
         "Intervals are 95% bootstrap intervals over companion clusters of whole bills",
         "(1,000 resamples; D-42 companion groups); means over folds count each fold once.", "",
         "**These scores are somewhat optimistic.** The model configuration was chosen on these",
         "same seven folds (D-55); the baselines were not tuned. The one-time 2026 test (D-06)",
         "is the unbiased estimate.", "",
         "## Chosen configuration", ""]  # fmt: skip
    for j in mx.STAGE_MODELS:
        s = sel["stages"][str(j)]
        L.append(f"- **P{j}**: {s['choice']} (stage log loss {s['mean_log_loss'][s['choice']]:.4f}"
                 f"; linear {s['mean_log_loss'].get('linear', float('nan')):.4f}, tree "
                 f"{s['mean_log_loss'].get('tree', float('nan')):.4f}, blend "
                 f"{s['mean_log_loss'].get('blend', float('nan')):.4f}); calibrator "
                 f"{calib['stages'][str(j)]['choice']}")  # fmt: skip
    L += [
        f"- **Headline calibrator**: {calib['headline']['choice']}",
        "",
        "Details: `reports/backtest/model_selection.md`, `model/selected_config.json`.",
        "",
    ]
    L += [
        "## Mean over the seven folds",
        "",
        "| checkpoint | model | Brier | log loss | AUC | ECE | Brier skill vs B3 | vs B1 | vs B2 "
        "| bills |",
        "|---|---|---|---|---|---|---|---|---|---:|",
    ]
    for checkpoint in CHECKPOINTS:
        for m in MODELS:
            s = r["pooled"][checkpoint][m]
            L.append(f"| {checkpoint} | {m} | {_f(s['brier'])} {_ci_s(s['brier_ci'])} | "
                     f"{_f(s['log_loss'])} {_ci_s(s['log_loss_ci'])} | {_f(s['auc'], 3)} "
                     f"{_ci_s(s['auc_ci'], 3)} | {_f(s['ece'], 3)} {_ci_s(s['ece_ci'], 3)} | "
                     f"{_f(s['bss_B3'], 3)} {_ci_s(s['bss_B3_ci'], 3)} | {_f(s['bss_B1'], 3)} "
                     f"{_ci_s(s['bss_B1_ci'], 3)} | {_f(s['bss_B2'], 3)} "
                     f"{_ci_s(s['bss_B2_ci'], 3)} | {s['n_bills']} |")  # fmt: skip
    L += [
        "",
        "Each checkpoint row is one open bill, so bills = rows here. Companion clusters "
        "resampled: "
        + ", ".join(f"{c} {r['pooled'][c]['staged']['n_clusters']:,}" for c in CHECKPOINTS)
        + ".",
        "",
        "## Against B3, the reference",
        "",
        "Differences staged - B3 (negative is better), mean over folds, paired bootstrap:",
        "",
        "| checkpoint | Brier difference | log loss difference |",
        "|---|---|---|",
    ]
    for checkpoint in CHECKPOINTS:
        s = r["pooled"][checkpoint]["staged"]
        b3 = r["pooled"][checkpoint]["B3"]
        L.append(f"| {checkpoint} | {_f(s['brier'] - b3['brier'])} "
                 f"{_ci_s(s['brier_minus_B3_ci'])} | {_f(s['log_loss'] - b3['log_loss'])} "
                 f"{_ci_s(s['log_loss_minus_B3_ci'])} |")  # fmt: skip
    losing = folds_losing_to_b3(r["folds"])
    lost = [f"{c} {', '.join(f'{f} ({a:.4f} vs {b:.4f})' for f, a, b in losing[c])}"
            for c in CHECKPOINTS if losing[c]]  # fmt: skip
    folds_line = ("**Not in every fold.** Folds where the staged model's Brier is worse than "
                  "B3's (staged vs B3): " + "; ".join(lost) + ". It is better in every other "
                  "fold and checkpoint." if lost else
                  "**In every fold** the staged model's Brier is better than B3's at every "
                  "checkpoint.")  # fmt: skip
    unified = unified_government_folds()
    per_fold = []
    for fold in unified:
        lost_at = [c for c in CHECKPOINTS if any(f == fold for f, _, _ in losing[c])]
        per_fold.append(f"{fold} loses to B3 at: {', '.join(lost_at)}" if lost_at
                        else f"{fold} beats B3 at every checkpoint")  # fmt: skip
    folds_line += (f" Folds {' and '.join(unified)} are the unified-government sessions, the "
                   f"kind 2027 is: " + "; ".join(per_fold) + ".")  # fmt: skip
    L += ["", verdict_text(r["pooled"]), "", folds_line, "", "## Every fold (Brier / log loss)", ""]
    for checkpoint in CHECKPOINTS:
        L += [f"### {checkpoint}", "",
              "| fold | labels | bills | base rate | " + " | ".join(MODELS) + " |",
              "|---|---|---:|---:|" + "---|" * len(MODELS)]  # fmt: skip
        for fold, data in r["folds"].items():
            c = data["checkpoints"][checkpoint]
            cells = " | ".join(f"{_f(c['models'][m]['brier'])} / {_f(c['models'][m]['log_loss'])}"
                               for m in MODELS)  # fmt: skip
            L.append(f"| {fold} | {data['label_source']} | {c['n_bills']} | "
                     f"{_f(c['base_rate'], 3)} | {cells} |")  # fmt: skip
        L.append("")
    L += ["## Murphy decomposition (staged model, mean over folds)", "",
          "Brier = reliability - resolution + uncertainty (+ a binning remainder).", "",
          "| checkpoint | Brier | reliability | resolution | uncertainty | remainder |",
          "|---|---|---|---|---|---|"]  # fmt: skip
    for checkpoint in CHECKPOINTS:
        parts = [d["checkpoints"][checkpoint]["models"]["staged"]["murphy"]
                 for d in r["folds"].values()]  # fmt: skip
        mean = {k: float(np.mean([p[k] for p in parts])) for k in parts[0]}
        L.append(f"| {checkpoint} | {_f(mean['brier'])} | {_f(mean['reliability'])} | "
                 f"{_f(mean['resolution'])} | {_f(mean['uncertainty'])} | "
                 f"{_f(mean['remainder'])} |")  # fmt: skip
    L += [
        "",
        "## Reliability (staged model, folds pooled)",
        "",
        "Plots: `reports/backtest/reliability_<checkpoint>.svg`.",
        "",
        "**Bins whose mean forecast is outside the 95% Wilson interval of the observed rate** "
        "(a known limitation; no calibrator is applied, D-55):",
        "",
    ]
    for checkpoint in CHECKPOINTS:  # fixed order, also after a JSON round trip
        bins = r["pooled_reliability"][checkpoint]
        off = [f"{b['bin_lo']:.1f}-{b['bin_hi']:.1f} ({b['n']} bills: forecast "
               f"{b['mean_p']:.3f}, observed {b['observed']:.3f})"
               for b in miscalibrated_bins(bins)]  # fmt: skip
        L.append(f"- {checkpoint}: " + ("; ".join(off) if off else "none"))
    L.append("")
    for checkpoint in CHECKPOINTS:  # fixed order, also after a JSON round trip
        bins = r["pooled_reliability"][checkpoint]
        L += [f"### {checkpoint}", "", "| bin | bills | mean forecast | observed | Wilson 95% |",
              "|---|---:|---:|---:|---|"]  # fmt: skip
        for b in bins:
            L.append(
                f"| {b['bin_lo']:.1f}-{b['bin_hi']:.1f} | {b['n']} | {_f(b['mean_p'], 3)} | "
                f"{_f(b['observed'], 3)} | {_ci_s([b['wilson_lo'], b['wilson_hi']], 3)} |"
            )
        L.append("")
    L += ["## Stage-level forecasts (resolved by crossover; the interim scorecard)", "",
          "| checkpoint | milestone | fold | bills | base rate | Brier | log loss | AUC | ECE |",
          "|---|---|---|---:|---:|---|---|---|---|"]  # fmt: skip
    for s in r["stage_level"]:
        L.append(f"| {s['checkpoint']} | {s['milestone']} | {s['fold']} | {s['n_bills']} | "
                 f"{_f(s['base_rate'], 3)} | {_f(s['brier'])} | {_f(s['log_loss'])} | "
                 f"{_f(s['auc'], 3)} | {_f(s['ece'], 3)} |")  # fmt: skip
    L += ["", "## Breakdowns (staged model, folds pooled)", "",
          "Calibration-in-the-large = mean forecast - observed rate; **flagged** when off by",
          "more than 5 points. Topic is not available (no topic source for the live session,",
          "D-45).", "",
          "| checkpoint | group | value | bills | mean forecast | observed | gap | Brier |",
          "|---|---|---|---:|---:|---:|---:|---:|"]  # fmt: skip
    for b in r["breakdowns"]:
        flag = " **flagged**" if b["flag"] else ""
        L.append(f"| {b['checkpoint']} | {b['group']} | {b['value']} | {b['n_bills']} | "
                 f"{_f(b['mean_p'], 3)} | {_f(b['observed'], 3)} | {_f(b['citl'], 3)}{flag} | "
                 f"{_f(b['brier'])} |")  # fmt: skip
    L += ["", "## Political groups, fold by fold", "",
          "Calibration-in-the-large (mean forecast - observed rate) per fold, staged model and",
          "B3. 2020 and 2021 were sessions of unified government, like 2027.", "",
          "| checkpoint | group | value | fold | bills | observed | gap staged | gap B3 |",
          "|---|---|---|---|---:|---:|---:|---:|"]  # fmt: skip
    for b in r["breakdowns_by_fold"]:
        flag = " **flagged**" if abs(b["citl_staged"]) > CITL_FLAG else ""
        L.append(f"| {b['checkpoint']} | {b['group']} | {b['value']} | {b['fold']} | "
                 f"{b['n_bills']} | {_f(b['observed'], 3)} | {_f(b['citl_staged'], 3)}{flag} | "
                 f"{_f(b['citl_B3'], 3)} |")  # fmt: skip
    L += [
        "",
        "## Secondary targets (mean over folds)",
        "",
        "| view | checkpoint | model | Brier | log loss | bills |",
        "|---|---|---|---|---|---:|",
    ]
    for s in r["secondary"]:
        L.append(f"| {s['view']} | {s['checkpoint']} | {s['model']} | {_f(s['brier'])} | "
                 f"{_f(s['log_loss'])} | {s['n_bills']} |")  # fmt: skip
    L += ["", "## Does the LegiScan history help? (D-05 sensitivity, not used for selection)", "",
          "Chosen stage models, uncalibrated, trained on the full history (2016 on) or on LIS",
          "sessions only (2023 on). Caveat: the LIS-only rows still carry prior-session features",
          "(patron and committee rates) computed from 2021-2022 LegiScan labels, and fold 2024's",
          "tree sizes come from the full-history fit, so this understates the LegiScan years'",
          "contribution somewhat.", "",
          "| fold | checkpoint | training | bills | Brier | log loss | AUC |",
          "|---|---|---|---:|---|---|---|"]  # fmt: skip
    for s in sorted(r["lis_only"], key=lambda s: (s["fold"], CHECKPOINTS.index(s["checkpoint"]),
                                                   s["training"])):  # fmt: skip
        L.append(
            f"| {s['fold']} | {s['checkpoint']} | {s['training']} | {s['n_bills']} | "
            f"{_f(s['brier'])} | {_f(s['log_loss'])} | {_f(s['auc'], 3)} |"
        )
    L += ["", "## Calibration choices", "",
          "Rolling: each fold's calibrator is fitted on earlier folds only; chosen by mean log",
          "loss over folds 2020-2025 (fold 2019 has no earlier fold and stays uncalibrated).", "",
          "| map | none | platt | isotonic | chosen |", "|---|---|---|---|---|"]  # fmt: skip
    rows = [(f"P{j}", calib["stages"][str(j)]) for j in mx.STAGE_MODELS]
    rows.append(("headline", calib["headline"]))
    for name, c in rows:
        s = c["mean_log_loss_2020_2025"]
        L.append(
            f"| {name} | {_f(s['none'])} | {_f(s['platt'])} | {_f(s['isotonic'])} | {c['choice']} |"
        )
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------------------------------------
# The whole backtest


def bill_attributes(
    con: duckdb.DuckDBPyConnection, through: int | None = None, *, _allow_test: bool = False
) -> pl.DataFrame:
    """Per bill of the sessions up to `through` (default: the last before the test session):
    `is_carryover` (for breakdowns) and `cluster`, its companion group or itself (for the
    bootstrap). The test session needs the one-time test's flag, as in `fold_frame`."""
    splits = load_splits()
    through = splits.test_session - 1 if through is None else through
    if through >= splits.test_session and not _allow_test:
        raise TestSessionError(f"bill attributes of {splits.test_session} are for the one-time "
                               "test only (D-06)")  # fmt: skip
    return con.sql(
        """
        SELECT b.bill_key, o.is_carryover, coalesce(b.companion_group_id, b.bill_key) AS cluster
        FROM dim_bill b JOIN label_bill_outcome o USING (bill_key)
        WHERE CAST(substr(b.session_code, 1, 4) AS INTEGER) <= ?
        """,
        params=[through],
    ).pl()


def backtest(con: duckdb.DuckDBPyConnection, fixed: bool = False) -> dict:
    """Score the folds 2019-2025 with the selected stage models. With `fixed`, the calibrators
    are the ones selected_config.json stores, so nothing is chosen: the rerun of an existing
    configuration on rebuilt data (D-57) changes the data only, never a choice."""
    frame = tr.load_frame(con)
    frame = frame.join(bill_attributes(con), on="bill_key", how="left")
    selected = load_selected()
    stored = selected["calibration"] if fixed else {"stages": None, "headline": None}
    stage = stage_predictions(frame, selected)
    stage, stage_cal = calibrate_stages(stage, kinds=stored["stages"])
    target = frame.filter(pl.col("session_year") >= FIRST_FOLD)

    rows = headline(stage, target, "p_cal")
    p_head, head_cal = calibrate_headline(rows.sort("fold", "bill_key", "snapshot_date"),
                                          kind=stored["headline"])  # fmt: skip
    rows = rows.sort("fold", "bill_key", "snapshot_date").with_columns(
        pl.Series("p_staged", p_head)
    )
    folds = backtest_folds()
    rows = add_comparisons(rows, stage, target, frame, selected, folds)
    base = baseline_predictions(frame, folds)

    folds_out, fold_reps, pooled_bins, scored_parts = {}, {c: [] for c in CHECKPOINTS}, {}, []
    fold_scores = {c: [] for c in CHECKPOINTS}
    for fold in folds:
        data, reps, parts = score_fold_checkpoints(rows, base, fold)
        for checkpoint in CHECKPOINTS:
            fold_reps[checkpoint].append(reps[checkpoint])
            fold_scores[checkpoint].append(data["checkpoints"][checkpoint])
        scored_parts += parts
        folds_out[str(fold.target_year)] = data
        log.info("event=fold_scored fold=%d", fold.target_year)
    scored = pl.concat(scored_parts, how="diagonal_relaxed")
    for checkpoint in CHECKPOINTS:
        part = scored.filter(pl.col("checkpoint") == checkpoint)
        pooled_bins[checkpoint] = metrics.reliability(part["p_staged"].to_numpy(),
                                                      part["enacted"].to_numpy())  # fmt: skip
    pooled_scores = {c: pooled(fold_reps[c], fold_scores[c]) for c in CHECKPOINTS}
    verdict = verdict_text(pooled_scores)
    result = {
        "selected": selected,
        "calibration": {"stages": stage_cal, "headline": head_cal},
        "folds": folds_out,
        "pooled": pooled_scores,
        "pooled_reliability": pooled_bins,
        "verdict": verdict,
        "stage_level": stage_level(rows),
        "breakdowns": breakdowns(scored),
        "breakdowns_by_fold": breakdowns_by_fold(scored),
        "secondary": secondary(scored),
        "lis_only": lis_only(frame, selected, stage),
    }
    PREDICTIONS.parent.mkdir(parents=True, exist_ok=True)
    scored.write_parquet(PREDICTIONS)
    sel = dict(selected)
    sel["calibration"] = {"stages": {j: c["choice"] for j, c in stage_cal.items()},
                          "headline": head_cal["choice"]}  # fmt: skip
    tr.write_atomic(tr.SELECTED, json.dumps(sel, indent=2, sort_keys=True) + "\n")
    return result


# ---------------------------------------------------------------------------------------------
# The one-time test (D-06) and its rehearsal
#
# One code path, two modes. `--run-test` trains on every session before 2026 with the committed
# configuration and scores 2026, once. `--rehearse` runs the same functions with 2025 as the
# test year, trained on 2016-2024, refitting every model from scratch; it must reproduce the
# committed 2025 fold (reports/backtest/2025/metrics.json) byte for byte, which shows that the
# test path computes exactly what the backtest computed. The rehearsal reads no 2026 row (it
# goes through the guarded readers without the test flag), writes only to data/_local, and
# never touches config/splits.yaml or docs/DECISIONS.md.

DECISIONS = REPO_ROOT / "docs" / "DECISIONS.md"
TEST_LOG_PLACEHOLDER = "- **Test run log:** _(the evaluation script appends here)_"
CONFIRM_FLAG = "--confirm-one-time-test"


# A second copy of the real run's attempt record, outside the repository, so deleting the
# uncommitted reports directory cannot erase the trace of a read.
STATE_DIR = Path.home() / ".local" / "state" / "bill-odds"
REHEARSAL_DIR = REPO_ROOT / "data" / "_local" / "test_rehearsal"
PACKAGES = ("duckdb", "lightgbm", "numpy", "polars", "scikit-learn", "scipy")


class TestRefused(RuntimeError):
    """The one-time test will not start: a precondition is not met. Nothing was read."""


@dataclass(frozen=True)
class TestMode:
    name: str  # "test" or "rehearsal"
    fold: Fold
    out_dir: Path  # reports and the attempt record
    work_dir: Path  # predictions (gitignored)
    reads_test_session: bool
    logs_result: bool  # sets test_run_logged and appends to D-06
    state_file: Path | None = None  # the second attempt record (real run only)


_CLEARANCE_KEY = object()


@dataclass(frozen=True)
class Clearance:
    """Issued by `preflight` only. `run_test` reads the test session only with one."""

    commit: str
    key: object = field(repr=False, compare=False)


def test_mode(rehearsal: bool) -> TestMode:
    splits = load_splits()
    local = REPO_ROOT / "data" / "_local"
    if rehearsal:
        fold = backtest_folds(splits)[-1]  # 2025, trained on 2016-2024
        return TestMode("rehearsal", fold, REHEARSAL_DIR, REHEARSAL_DIR,
                        reads_test_session=False, logs_result=False)  # fmt: skip
    fold = one_time_test_fold(splits)  # refuses once test_run_logged is true
    year = fold.target_year
    return TestMode("test", fold, REPO_ROOT / "reports" / f"test_{year}", local / f"test_{year}",
                    reads_test_session=True, logs_result=True,
                    state_file=STATE_DIR / f"test_{year}_attempts.json")  # fmt: skip


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True,
                          check=True).stdout  # fmt: skip


def preflight(
    mode: TestMode, *, confirmed: bool, after_crash: bool, git=_git, environment=None
) -> Clearance:
    """Every precondition of the real run, checked before any test-session read. Returns the
    clearance `run_test` needs. Raises TestRefused with the reason.

    The 2026 session is scored at most once: an attempt that wrote results (or got further) is
    final. `--after-crash` reruns only an attempt that stopped before writing results, with the
    configuration of the first attempt. `environment` checks that the data, the code and the
    packages are the ones a passing rehearsal verified at this commit."""
    splits = load_splits()
    if splits.test_run_logged:
        raise TestRefused("test_run_logged is already true: the one-time test has run (D-06)")
    if not confirmed:
        raise TestRefused(f"the one-time test reads {mode.fold.target_year} once and cannot be "
                          f"undone; pass {CONFIRM_FLAG} to run it")  # fmt: skip
    check_log_targets()
    dirty = git("status", "--porcelain").strip()
    if dirty:
        raise TestRefused(f"the git tree is not clean; commit or remove these first:\n{dirty}")
    selected = tr.SELECTED.relative_to(REPO_ROOT).as_posix()
    if not git("ls-files", selected).strip() or git("diff", "--name-only", "HEAD", "--",
                                                    selected).strip():  # fmt: skip
        raise TestRefused(f"{selected} is not committed as it stands")
    kinds = load_selected().get("calibration")
    if kinds is None:
        raise TestRefused(f"{selected} has no calibration choice; run the backtest first")
    if {*kinds["stages"].values(), kinds["headline"]} != {"none"}:
        raise TestRefused("only the 'none' calibrator is rehearsed (fold_forecasts)")
    attempts = _read_attempts(mode)
    final = [a for a in attempts
             if a["status"] in ("scored", "complete") or a.get("results_written")]  # fmt: skip
    if final:
        raise TestRefused(f"an earlier attempt scored {mode.fold.target_year} (status "
                          f"{final[-1]['status']}); it cannot be scored again")  # fmt: skip
    if attempts and not after_crash:
        last = attempts[-1]
        raise TestRefused(
            f"an earlier attempt exists ({mode.out_dir / 'attempt.json'}: status "
            f"{last['status']}, test session read: {last['test_session_read']}). Record it in "
            "D-06, commit the record, then rerun with --after-crash"
        )
    if after_crash and not attempts:
        raise TestRefused("--after-crash was given, but there is no earlier attempt record")
    commit = git("rev-parse", "HEAD").strip()
    if after_crash:
        first = attempts[0]["commit"]
        if git("show", f"{first}:{selected}") != git("show", f"HEAD:{selected}"):
            raise TestRefused(f"{selected} changed since the first attempt ({first}); a rerun "
                              "must use the same configuration")  # fmt: skip
    (environment or check_environment)(commit)
    return Clearance(commit, _CLEARANCE_KEY)


def check_log_targets() -> None:
    """The two edits the real run makes at the end must be possible: D-06 holds its log
    placeholder once and config/splits.yaml one `test_run_logged: false` line. A D-06 entry
    without the flag (a stop between the two edits) is refused here, before any read."""
    if DECISIONS.read_text().count(TEST_LOG_PLACEHOLDER) != 1:
        raise TestRefused("D-06 has no unfilled test log: the test result is already logged")
    if len(re.findall(r"^test_run_logged: false\b", SPLITS_YAML.read_text(), re.M)) != 1:
        raise TestRefused("config/splits.yaml must have exactly one 'test_run_logged: false'")


def package_versions() -> dict[str, str]:
    return {p: importlib.metadata.version(p) for p in PACKAGES}


def check_environment(commit: str) -> None:
    """The real run must use what the rehearsal verified: a rehearsal at this commit that
    reproduced the committed 2025 fold byte for byte, the same package versions, and the same
    2016-2025 data (fingerprint), which must also be the data of the committed backtest."""
    tr._import_lightgbm()  # fails here, not after the test session is read
    records = (_read_json(REHEARSAL_DIR / "attempt.json") or {}).get("attempts", [])
    ok = [a for a in records if a.get("identical") is True and a["status"] == "scored"
          and a.get("tree_dirty") == ""]  # fmt: skip
    if not ok or ok[-1]["commit"] != commit:
        raise TestRefused(f"no passing rehearsal on a clean tree at commit {commit}: commit, "
                          "then run --rehearse")  # fmt: skip
    rehearsal = ok[-1]
    if rehearsal.get("versions") != package_versions():
        raise TestRefused("package versions differ from the rehearsal's")
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        current = tr.data_fingerprint(tr.load_frame(con))  # 2016-2025; refuses 2026
    if current != rehearsal.get("data_fingerprint") or current != _read_json(tr.FINGERPRINT):
        raise TestRefused("the 2016-2025 data differ from the rehearsal's or the backtest's")


def _read_json(path: Path) -> dict | None:
    return json.loads(path.read_text()) if path.exists() else None


def _read_attempts(mode: TestMode) -> list[dict]:
    """Every recorded attempt. The two copies are written together and must agree; if they do
    not (an edit, or a stop between the two writes), the run stops for a person to look."""
    copies = [mode.out_dir / "attempt.json", mode.state_file]
    lists = [_read_json(p)["attempts"] for p in copies if p is not None and p.exists()]
    if len(lists) == 2 and lists[0] != lists[1]:
        raise TestRefused(f"the attempt records {copies[0]} and {copies[1]} differ; reconcile "
                          "them by hand and record why in D-06")  # fmt: skip
    return lists[0] if lists else []


def _record_attempt(mode: TestMode, attempts: list[dict]) -> None:
    note = (
        "test_session_read is set to true just before the first query that can return "
        "test-session rows, so an attempt that stopped after that point counts as a read. "
        "results_written true (or status scored or complete) means the session was scored."
    )
    text = json.dumps({"note": note, "attempts": attempts}, indent=1, sort_keys=True) + "\n"
    _write(mode.out_dir / "attempt.json", text)
    if mode.state_file is not None:
        _write(mode.state_file, text)


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_frame(con: duckdb.DuckDBPyConnection, mode: TestMode) -> pl.DataFrame:
    """Every forecast row of the training sessions and the test year, with the features, the
    congestion ratio and the bill attributes: what `tr.load_frame` builds for the backtest,
    through the same guarded readers. Only the real test passes the test-session flag."""
    splits = load_splits()
    years = [*mode.fold.train_years, mode.fold.target_year]
    feats = [f.name for f in mx.active_features()]
    frame = fold_frame(con, years, feats, splits, _allow_test=mode.reads_test_session)
    frame = mx.add_congestion(frame)
    attrs = bill_attributes(con, mode.fold.target_year, _allow_test=mode.reads_test_session)
    return frame.join(attrs, on="bill_key", how="left")


def fold_forecasts(
    frame: pl.DataFrame, mode: TestMode, selected: dict
) -> tuple[pl.DataFrame, pl.DataFrame]:
    """The test year's forecasts by the committed configuration: the backtest's steps for one
    fold. Calibrators are the committed choices; only `none` is supported, because a fitted map
    would need the earlier folds' predictions and that path has not been rehearsed."""  # fmt: skip
    kinds = selected["calibration"]
    used = {*kinds["stages"].values(), kinds["headline"]}
    if used != {"none"}:
        raise NotImplementedError(f"calibrators {sorted(used)}: only 'none' is rehearsed")
    stage = fold_stage_predictions(frame, mode.fold, selected)
    stage = stage.with_columns(pl.Series("p_cal", cal.Calibrator("none").apply(
        stage["p"].to_numpy())))  # fmt: skip
    target = frame.filter(pl.col("session_year") == mode.fold.target_year)
    rows = headline(stage, target, "p_cal").sort("fold", "bill_key", "snapshot_date")
    rows = rows.with_columns(pl.Series("p_staged", cal.Calibrator("none").apply(
        rows["p_headline"].to_numpy())))  # fmt: skip
    rows = add_comparisons(rows, stage, target, frame, selected, [mode.fold])
    return rows, baseline_predictions(frame, [mode.fold])


def test_verdict(score: dict) -> str:
    """The D-06 rule at one checkpoint: beats B3 if both paired differences' intervals are
    below 0, loses if both are above 0, otherwise no clear difference."""
    s = score["models"]["staged"]
    cis = (s["brier_minus_B3_ci"], s["log_loss_minus_B3_ci"])
    if all(hi < 0 for _, hi in cis):
        return "beats B3"
    if all(lo > 0 for lo, _ in cis):
        return "loses to B3"
    return "no clear difference"


def run_test(
    con: duckdb.DuckDBPyConnection, mode: TestMode, commit: str, clearance: Clearance | None = None
) -> dict:
    """Train, forecast and score the test year; write the reports. The attempt record is
    written before the first read, and updated if the run stops with an error. Reading the
    test session needs the clearance `preflight` returns."""
    if mode.reads_test_session and (clearance is None or clearance.key is not _CLEARANCE_KEY
                                    or clearance.commit != commit):  # fmt: skip
        raise TestRefused("run_test reads the test session only with a clearance from preflight")
    attempts = _read_attempts(mode) if mode.reads_test_session else []
    attempt = {"mode": mode.name, "target_year": mode.fold.target_year, "commit": commit,
               "started_utc": _utc_now(), "status": "started",
               "test_session_read": mode.reads_test_session, "results_written": False,
               "versions": package_versions()}  # fmt: skip
    if not mode.reads_test_session:  # a rehearsal passes for its commit only on a clean tree
        attempt["tree_dirty"] = _git("status", "--porcelain").strip()
    attempts.append(attempt)
    _record_attempt(mode, attempts)
    try:
        selected = load_selected()
        frame = test_frame(con, mode)
        rows, base = fold_forecasts(frame, mode, selected)
        data, _, parts = score_fold_checkpoints(rows, base, mode.fold)
        scored = pl.concat(parts, how="diagonal_relaxed")
        result = {
            "mode": mode.name, "fold": mode.fold.target_year,
            "train_years": list(mode.fold.train_years), "commit": commit,
            "selected": selected, "metrics": data,
            "verdicts": {c: test_verdict(data["checkpoints"][c]) for c in CHECKPOINTS},
            "party": breakdowns_by_fold(scored, CHECKPOINTS),
            "breakdowns": breakdowns(scored), "secondary": secondary(scored),
            "stage_level": stage_level(rows),
        }  # fmt: skip
        if not mode.reads_test_session:  # the rehearsal frame is the backtest's 2016-2025
            attempt["data_fingerprint"] = tr.data_fingerprint(frame)
        attempt["results_written"] = True  # from here on the session counts as scored
        _record_attempt(mode, attempts)
        mode.work_dir.mkdir(parents=True, exist_ok=True)
        scored.write_parquet(mode.work_dir / "predictions.parquet")
        write_test_reports(mode, result)
    except BaseException as e:
        attempt.update(status="failed", error=f"{type(e).__name__}: {e}", ended_utc=_utc_now())
        _record_attempt(mode, attempts)
        raise
    attempt.update(status="scored", ended_utc=_utc_now())
    _record_attempt(mode, attempts)
    return result


def write_test_reports(mode: TestMode, result: dict) -> None:
    """metrics.json in the backtest folds' exact format, the summary, the full result and the
    reliability diagrams, all in the mode's own directory."""
    out = mode.out_dir
    _write(out / "metrics.json", json.dumps(result["metrics"], indent=1, sort_keys=True))
    _write(out / "result.json", json.dumps(result, indent=1, sort_keys=True, default=str))
    for checkpoint in CHECKPOINTS:
        bins = result["metrics"]["checkpoints"][checkpoint]["models"]["staged"]["reliability"]
        _write(
            out / f"reliability_{checkpoint}.svg",
            reliability_svg(bins, f"Staged model, {checkpoint}, {mode.fold.target_year}"),
        )
    _write(out / "summary.md", render_test_summary(result))


def render_test_summary(r: dict) -> str:
    year = r["fold"]
    title = "One-time test" if r["mode"] == "test" else "Rehearsal of the one-time test"
    L = [f"# {title}: {year}", "",
         "Written by `python -m model.evaluate "
         + ("--run-test`" if r["mode"] == "test" else "--rehearse`") + "; do not edit by hand.",
         "",
         f"Trained on {r['train_years'][0]}-{r['train_years'][-1]} with the committed "
         f"configuration (commit `{r['commit'] or 'not recorded'}`), scored on every bill open "
         f"in {year} at each checkpoint. Judged by the rule written in D-06 before the test: "
         "beats B3 if both paired differences' 95% intervals (1,000 companion-cluster "
         "resamples) are below 0, loses if both are above 0, otherwise no clear difference. "
         "Nothing is retuned on this result.", "",
         "| checkpoint | bills | Brier staged / B3 | staged - B3 Brier | log loss staged / B3 "
         "| staged - B3 log loss | AUC staged / B3 | ECE staged | result |",
         "|---|---:|---|---|---|---|---|---|---|"]  # fmt: skip
    for c in CHECKPOINTS:
        sc = r["metrics"]["checkpoints"][c]
        s, b3 = sc["models"]["staged"], sc["models"]["B3"]
        L.append(f"| {c} | {sc['n_bills']} | {_f(s['brier'])} / {_f(b3['brier'])} | "
                 f"{_f(s['brier'] - b3['brier'])} {_ci_s(s['brier_minus_B3_ci'])} | "
                 f"{_f(s['log_loss'])} / {_f(b3['log_loss'])} | "
                 f"{_f(s['log_loss'] - b3['log_loss'])} {_ci_s(s['log_loss_minus_B3_ci'])} | "
                 f"{_f(s['auc'], 3)} / {_f(b3['auc'], 3)} | {_f(s['ece'], 3)} "
                 f"{_ci_s(s['ece_ci'], 3)} | {r['verdicts'][c]} |")  # fmt: skip
    L += [
        "",
        "## Every model (Brier / log loss)",
        "",
        "| checkpoint | " + " | ".join(MODELS) + " |",
        "|---|" + "---|" * len(MODELS),
    ]
    for c in CHECKPOINTS:
        m = r["metrics"]["checkpoints"][c]["models"]
        L.append(f"| {c} | " + " | ".join(f"{_f(m[k]['brier'])} / {_f(m[k]['log_loss'])}"
                                          for k in MODELS) + " |")  # fmt: skip
    L += ["", "## Calibration (staged model)", ""]
    for c in CHECKPOINTS:
        bins = r["metrics"]["checkpoints"][c]["models"]["staged"]["reliability"]
        off = miscalibrated_bins(bins)
        L += [f"### {c}", "", "| bin | bills | mean forecast | observed | Wilson 95% |",
              "|---|---:|---:|---:|---|"]  # fmt: skip
        L += [f"| {b['bin_lo']:.1f}-{b['bin_hi']:.1f} | {b['n']} | {_f(b['mean_p'], 3)} | "
              f"{_f(b['observed'], 3)} | {_ci_s([b['wilson_lo'], b['wilson_hi']], 3)} |"
              for b in bins]  # fmt: skip
        L += ["", f"Bins whose forecast is outside the Wilson interval: {len(off)}.", ""]
    L += ["## By party (calibration-in-the-large: mean forecast - observed)", "",
          "| checkpoint | group | value | bills | observed | gap staged | gap B3 |",
          "|---|---|---|---:|---:|---|---|"]  # fmt: skip
    for b in r["party"]:
        flag = " **flagged**" if abs(b["citl_staged"]) > CITL_FLAG else ""
        L.append(f"| {b['checkpoint']} | {b['group']} | {b['value']} | {b['n_bills']} | "
                 f"{_f(b['observed'], 3)} | {_f(b['citl_staged'], 3)}{flag} | "
                 f"{_f(b['citl_B3'], 3)} |")  # fmt: skip
    L += [
        "",
        "## Secondary targets",
        "",
        "| view | checkpoint | model | Brier | log loss | bills |",
        "|---|---|---|---|---|---:|",
    ]
    L += [f"| {s['view']} | {s['checkpoint']} | {s['model']} | {_f(s['brier'])} | "
          f"{_f(s['log_loss'])} | {s['n_bills']} |" for s in r["secondary"]]  # fmt: skip
    return "\n".join(L) + "\n"


def rehearsal_comparison(result: dict, git=_git) -> tuple[bool, str]:
    """Compare the rehearsal's fold metrics with the committed backtest file, byte for byte,
    and the per-party rows with the saved backtest result. Returns (identical, report)."""
    year = result["fold"]
    committed = git("show", f"HEAD:reports/backtest/{year}/metrics.json")
    mine = json.dumps(result["metrics"], indent=1, sort_keys=True)
    same_metrics = mine == committed
    old = json.loads(committed)
    L = [f"# Rehearsal ({year}) vs the committed backtest fold", "",
         f"metrics.json byte-identical to HEAD:reports/backtest/{year}/metrics.json: "
         f"**{'yes' if same_metrics else 'NO'}**", "",
         "| checkpoint | model | Brier committed / rehearsal | log loss committed / rehearsal "
         "| AUC committed / rehearsal | same |", "|---|---|---|---|---|---|"]  # fmt: skip
    for c in CHECKPOINTS:
        for m in MODELS:
            a, b = (
                old["checkpoints"][c]["models"][m],
                result["metrics"]["checkpoints"][c]["models"][m],
            )
            same = all(a[k] == b[k] for k in ("brier", "log_loss", "auc", "brier_ci"))
            L.append(f"| {c} | {m} | {a['brier']:.6f} / {b['brier']:.6f} | "
                     f"{a['log_loss']:.6f} / {b['log_loss']:.6f} | {_f(a['auc'], 6)} / "
                     f"{_f(b['auc'], 6)} | {'yes' if same else 'NO'} |")  # fmt: skip
    same_party = False
    if not RESULT.exists():
        L += ["", f"Per-party rows: **NOT CHECKED**, {RESULT} is missing (run --backtest)"]
    else:
        saved = [
            b for b in json.loads(RESULT.read_text())["breakdowns_by_fold"] if b["fold"] == year
        ]
        mine_party = [b for b in result["party"] if b["checkpoint"] != "adjournment_eve"]
        same_party = saved == mine_party
        L += ["", f"Per-party rows (at filing, launch, crossover eve) equal to the saved backtest "
              f"result: **{'yes' if same_party else 'NO'}**"]  # fmt: skip
    return same_metrics and same_party, "\n".join(L) + "\n"


def log_test_result(mode: TestMode, result: dict) -> None:
    """The real run only: append the result to D-06, then set test_run_logged. A stop between
    the two leaves the D-06 entry; `check_log_targets` in the next preflight refuses it."""
    if not mode.logs_result:
        raise RuntimeError("a rehearsal never logs a result or sets test_run_logged")
    lines = ["- **Test run log:**", f"  - {_utc_now()} · commit `{result['commit']}` · "
             f"trained {result['train_years'][0]}-{result['train_years'][-1]}, scored "
             f"{result['fold']} (`reports/test_{result['fold']}/summary.md`)."]  # fmt: skip
    for c in CHECKPOINTS:
        s = result["metrics"]["checkpoints"][c]["models"]
        st, b3 = s["staged"], s["B3"]
        lines.append(f"  - {c}: {result['verdicts'][c]}. Brier {st['brier']:.4f} vs "
                     f"{b3['brier']:.4f}, difference {_ci_s(st['brier_minus_B3_ci'])}; "
                     f"log loss {st['log_loss']:.4f} vs {b3['log_loss']:.4f}, difference "
                     f"{_ci_s(st['log_loss_minus_B3_ci'])}.")  # fmt: skip
    append_test_log(DECISIONS, "\n".join(lines))
    set_test_run_logged(SPLITS_YAML)


def append_test_log(path: Path, entry: str) -> None:
    text = path.read_text()
    if text.count(TEST_LOG_PLACEHOLDER) != 1:
        raise RuntimeError(f"{path}: the D-06 test log placeholder is missing (already logged?)")
    _write(path, text.replace(TEST_LOG_PLACEHOLDER, entry))


def set_test_run_logged(path: Path) -> None:
    text = path.read_text()
    pattern = re.compile(r"^test_run_logged: false\b", re.MULTILINE)
    if len(pattern.findall(text)) != 1:
        raise RuntimeError(f"{path}: expected one 'test_run_logged: false' line")
    _write(path, pattern.sub("test_run_logged: true", text))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--backtest", action="store_true", help="score folds 2019-2025")
    parser.add_argument(
        "--render", action="store_true", help="rewrite the reports from the saved result"
    )
    parser.add_argument("--fixed-config", action="store_true",
                        help="with --backtest: keep selected_config.json's calibrators, choose "
                             "nothing (a rerun on rebuilt data)")  # fmt: skip
    parser.add_argument("--run-test", action="store_true",
                        help="the one-time 2026 test (D-06); needs " + CONFIRM_FLAG)  # fmt: skip
    parser.add_argument(CONFIRM_FLAG, dest="confirm", action="store_true",
                        help="confirm that the one-time test may read 2026, once")  # fmt: skip
    parser.add_argument("--after-crash", action="store_true",
                        help="rerun after a recorded, committed failed attempt")  # fmt: skip
    parser.add_argument(
        "--rehearse",
        action="store_true",
        help="the test's code path on 2025 (trained 2016-2024); data/_local only",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.render:
        write_reports(json.loads(RESULT.read_text()))
        return 0
    if args.rehearse:
        mode = test_mode(rehearsal=True)
        with duckdb.connect(str(DB_PATH), read_only=True) as con:
            result = run_test(con, mode, commit=_git("rev-parse", "HEAD").strip())
        same, report = rehearsal_comparison(result)
        _write(mode.out_dir / "comparison.md", report)
        attempts = _read_json(mode.out_dir / "attempt.json")["attempts"]
        attempts[-1].update(identical=same)
        _record_attempt(mode, attempts)
        print(report)
        return 0 if same else 1
    if args.run_test:
        try:
            mode = test_mode(rehearsal=False)
            clearance = preflight(mode, confirmed=args.confirm, after_crash=args.after_crash)
        except (TestRefused, TestSessionError) as e:
            print(f"refused, nothing read: {e}", file=sys.stderr)
            return 2
        with duckdb.connect(str(DB_PATH), read_only=True) as con:
            result = run_test(con, mode, clearance.commit, clearance)
        log_test_result(mode, result)
        attempts = _read_attempts(mode)
        attempts[-1].update(status="complete", logged_utc=_utc_now())
        _record_attempt(mode, attempts)
        print((mode.out_dir / "summary.md").read_text())
        return 0
    if not args.backtest:
        parser.error("pass --backtest (the one-time 2026 test is not built yet)")
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        result = backtest(con, fixed=args.fixed_config)
    write_reports(result)
    log.info("event=backtest_written dir=%s", REPORT_DIR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
