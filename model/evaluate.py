"""Backtest evaluation (D-55): how good would the forecasts have been, fold by fold?

    python -m model.evaluate --backtest

For each fold 2019-2025 and each checkpoint (D-10, D-54), only bills still open at that
checkpoint are scored, each once, on whether it was enacted. The 2026 one-time test (D-06) is
not run here.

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
import json
import logging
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
from model.splits import CHECKPOINTS, backtest_folds, load_splits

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
    parts = []
    for j in mx.STAGE_MODELS:
        spec = selected["stages"][str(j)]
        cols = {}
        for kind in ("linear", "tree"):
            if spec[kind] is not None:
                cfg = tr.config_from_dict(spec[kind])
                cols[kind] = tr.oof_predictions(frame, j, cfg).rename({"p": f"p_{kind}"})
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


def calibrate_headline(rows: pl.DataFrame) -> tuple[np.ndarray, dict]:
    """Rolling headline calibrator fitted on all earlier-fold bill-days; chosen by mean log loss
    over the checkpoint rows of folds after the first."""
    folds = rows["fold"].to_numpy()
    p = rows["p_headline"].to_numpy()
    y = rows["enacted"].to_numpy().astype(float)
    flags = [f"is_{c}" for c in CHECKPOINTS]
    at_cp = rows.select(pl.any_horizontal(flags)).to_series().to_numpy()
    scores, outs = {}, {}
    for kind in cal.KINDS:
        outs[kind] = _rolling_fit_apply(kind, folds, p, y, np.ones_like(at_cp, dtype=bool))
        per_fold = [
            metrics.log_loss(outs[kind][at_cp & (folds == f)], y[at_cp & (folds == f)])
            for f in np.unique(folds) if f > FIRST_FOLD
        ]  # fmt: skip
        scores[kind] = float(np.mean(per_fold))
    pick = min(cal.KINDS, key=lambda k: (scores[k], cal.KINDS.index(k)))
    return outs[pick], {"choice": pick, "mean_log_loss_2020_2025": scores}


# ---------------------------------------------------------------------------------------------
# Comparison models


def direct_lr(frame: pl.DataFrame, cfg: tr.LinearConfig) -> pl.DataFrame:
    """One logistic regression on P(enacted) over all rows, per fold (sanity benchmark)."""
    feats = tr.features_for(cfg)
    parts = []
    for fold in backtest_folds():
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


def baseline_predictions(frame: pl.DataFrame) -> pl.DataFrame:
    """B1-B3 at each checkpoint row of each fold, fitted on the fold's training sessions."""
    parts = []
    for fold in backtest_folds():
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


def score_checkpoint(table: pl.DataFrame, seed: int) -> tuple[dict, dict]:
    """Scores of every model on one fold's checkpoint rows (one row per open bill), with
    bootstrap replicates kept for pooling across folds."""
    if table["bill_key"].n_unique() != table.height:
        raise ValueError("a checkpoint table must hold one row per bill")
    y = table["enacted"].to_numpy().astype(float)
    clusters = (table["cluster"] if "cluster" in table.columns else table["bill_key"]).to_numpy()
    idx = _boot_indices(clusters, seed)
    out = {"n_bills": int(table["bill_key"].n_unique()), "n_rows": table.height,
           "n_clusters": int(np.unique(clusters).size),
           "base_rate": float(y.mean()), "models": {}}  # fmt: skip
    reps: dict[str, dict[str, np.ndarray]] = {}
    for m in MODELS:
        p = table[f"p_{m}"].to_numpy()
        res = {"brier": metrics.brier(p, y), "log_loss": metrics.log_loss(p, y),
               "auc": metrics.auc(p, y), "ece": metrics.ece(p, y),
               "murphy": metrics.murphy(p, y), "reliability": metrics.reliability(p, y),
               "mean_p": float(p.mean())}  # fmt: skip
        reps[m] = {k: f(p, y, idx) for k, f in BOOT.items()}
        for k in BOOT:
            res[f"{k}_ci"] = _ci(reps[m][k])
        out["models"][m] = res
    for m in MODELS:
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


def breakdowns_by_fold(scored: pl.DataFrame) -> list[dict]:
    """Calibration-in-the-large per fold for the political groups, staged model and B3: a
    pooled gap can hide one bad year (a regime change) or opposite errors that cancel."""
    out = []
    for checkpoint in ("at_filing", "launch", "crossover_eve"):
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
    from model.splits import Fold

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
         "2023-2025 on LIS labels (D-05). The 2026 test session has not been read.",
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


def bill_attributes(con: duckdb.DuckDBPyConnection) -> pl.DataFrame:
    """Per bill, sessions before the test session only: `is_carryover` (for breakdowns) and
    `cluster`, its companion group or itself (for the bootstrap)."""
    test = load_splits().test_session
    return con.sql(
        """
        SELECT b.bill_key, o.is_carryover, coalesce(b.companion_group_id, b.bill_key) AS cluster
        FROM dim_bill b JOIN label_bill_outcome o USING (bill_key)
        WHERE CAST(substr(b.session_code, 1, 4) AS INTEGER) < ?
        """,
        params=[test],
    ).pl()


def backtest(con: duckdb.DuckDBPyConnection) -> dict:
    frame = tr.load_frame(con)
    frame = frame.join(bill_attributes(con), on="bill_key", how="left")
    selected = load_selected()
    stage = stage_predictions(frame, selected)
    stage, stage_cal = calibrate_stages(stage)
    target = frame.filter(pl.col("session_year") >= FIRST_FOLD)

    rows = headline(stage, target, "p_cal")
    p_head, head_cal = calibrate_headline(rows.sort("fold", "bill_key", "snapshot_date"))
    rows = rows.sort("fold", "bill_key", "snapshot_date").with_columns(
        pl.Series("p_staged", p_head)
    )
    for kind in ("linear", "tree"):
        if stage[f"p_{kind}"].null_count() == 0:
            alone = headline(stage, target, f"p_{kind}").select(
                "bill_key", "snapshot_date", pl.col("p_headline").alias(f"p_staged_{kind}")
            )
            rows = rows.join(alone, on=["bill_key", "snapshot_date"], how="left")
        else:
            rows = rows.with_columns(pl.lit(None, pl.Float64).alias(f"p_staged_{kind}"))
    best_lr = tr.config_from_dict(selected["stages"]["1"]["linear"])
    rows = rows.join(direct_lr(frame, tr.LinearConfig(C=best_lr.C, half_life=best_lr.half_life)),
                     on=["bill_key", "snapshot_date"], how="left")  # fmt: skip
    rows = rows.rename({"p_direct": "p_direct_lr"})
    base = baseline_predictions(frame)

    folds_out, fold_reps, pooled_bins, scored_parts = {}, {c: [] for c in CHECKPOINTS}, {}, []
    fold_scores = {c: [] for c in CHECKPOINTS}
    for i, fold in enumerate(backtest_folds()):
        data = {"fold": fold.target_year, "label_source": fold.label_source, "checkpoints": {}}
        for k, checkpoint in enumerate(CHECKPOINTS):
            t = rows.filter((pl.col("fold") == fold.target_year) & pl.col(f"is_{checkpoint}"))
            t = t.join(base.filter(pl.col("checkpoint") == checkpoint),
                       on=["bill_key", "snapshot_date"])  # fmt: skip
            missing = [m for m in MODELS if t[f"p_{m}"].null_count()]
            if missing:
                raise ValueError(f"{fold.target_year} {checkpoint}: no forecasts from {missing}")
            score, reps = score_checkpoint(t, BOOT_SEED + 100 * i + k)
            data["checkpoints"][checkpoint] = score
            fold_reps[checkpoint].append(reps)
            fold_scores[checkpoint].append(score)
            scored_parts.append(t.with_columns(pl.lit(checkpoint).alias("checkpoint")))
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--backtest", action="store_true", help="score folds 2019-2025")
    parser.add_argument(
        "--render", action="store_true", help="rewrite the reports from the saved result"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.render:
        write_reports(json.loads(RESULT.read_text()))
        return 0
    if not args.backtest:
        parser.error("pass --backtest (the one-time 2026 test is not built yet)")
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        result = backtest(con)
    write_reports(result)
    log.info("event=backtest_written dir=%s", REPORT_DIR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
