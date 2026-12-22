"""Baselines: the simple models every real model must beat (D-10, D-51, D-54).

    uv run python -m model.baselines --backtest   # fit per fold, score, write reports/backtest/
    uv run python -m model.baselines --fit        # the live skeleton's Baseline 2 table

Each baseline is a table of enactment rates, one per cell:

- **B1**: one cell, the share of earlier bills that became law;
- **B2**: P(enacted | current_stage, is_short_session), 4 x 2 cells;
- **B3**: P(enacted | current_stage, patron_is_majority, patron_matches_governor_party,
  unified_government), 4 x 2 x 2 x 2 cells.

**What is counted.** Each training bill counts once in a cell, never once per day.
- **At a checkpoint (the backtest).** B2 and B3 count the training bills open at the same
  checkpoint: "stage 0 on crossover eve in a short session" means, of the bills still at stage 0
  the day before crossover in earlier odd-year sessions, the share that became law. That is the
  population the scorecard scores (each open bill once per checkpoint).
- **Pooled (the live skeleton's table, and the fallback).** Every bill that was ever open in the
  cell (`feat_bill_day` stops the day before resolution). This over-represents quick bills at
  a late checkpoint: most bills leave stage 0 fast, but those still there on crossover eve
  nearly all die, so the pooled stage-0 rate is far too high for them.
- B1 counts each bill once, whatever the date.

**Smoothing.** Additive smoothing adds imaginary bills to every cell. A checkpoint rate gets two
imaginary bills at the pooled rate of its cell (see `predict`). The pooled rates: B1 and B2 add
one enacted and one failed bill (Laplace, alpha = 1): p = (k + 1) / (n + 2). This only keeps a
small cell from claiming exactly 0% or 100%, which a forecast for an open bill must never do.
B3's cells are finer, and some are empty in early folds: no session before 2020 had unified
government, so the 2019 and 2020 folds have no unified cells at all. Shrinking those toward 50%
would be silly. Instead B3 adds two imaginary bills at its stage's rate:
p = (k + 2 p_stage) / (n + 2), where p_stage is the Laplace rate of all training bills at that
stage. An empty cell then gets the stage rate, and a cell with thousands of bills keeps its own
rate.

**Honest backtest.** Each fold's rates are fitted on that fold's training sessions only
(model/splits.py), with equal weight per session (the recency weights of D-07 belong to the
real models). The 2026 test session is never read. Folds 2019-2022 are scored on
LegiScan-sourced labels, and the report says so.

**Why these baselines.** Stage is the strongest single signal (a bill that passed both chambers
is nearly always signed), and short odd-year sessions pass a different share of bills than
60-day even-year ones. B3 adds who holds power: the patron's party relative to the chamber
majority and to the governor, and whether one party holds all three. A model that cannot beat
B3 is not worth its complexity; B3 is the reference for the Brier skill score (D-10).
"""

from __future__ import annotations

import argparse
import csv
import logging
from dataclasses import dataclass
from pathlib import Path

import duckdb
import polars as pl
import yaml

from ingest.build_warehouse import DB_PATH
from model import metrics
from model.splits import CHECKPOINTS, Fold, backtest_folds, fold_frame, load_splits

REPO_ROOT = Path(__file__).resolve().parents[1]
PRIORS_DIR = REPO_ROOT / "model" / "priors"
BASELINE2_CSV = PRIORS_DIR / "baseline2.csv"
SPLITS_YAML = REPO_ROOT / "config" / "splits.yaml"
REPORT_DIR = REPO_ROOT / "reports" / "backtest"

# Additive smoothing: one imaginary success and one imaginary failure per cell (see docstring).
SMOOTHING_ALPHA = 1.0
# current_stage is the highest milestone reached by d (model/feature_registry.yaml):
# 0 none yet, 1 cleared a committee (M1), 2 passed a chamber (M2), 3 enrolled (M3).
# 4 (enacted) never appears: the spine stops before resolution.
STAGES = (0, 1, 2, 3)

log = logging.getLogger("model.baselines")


class NoCellError(ValueError):
    """A row falls in a cell the training data never filled, and there is nothing to fall back
    on (B2 has no parent cell)."""


@dataclass(frozen=True)
class Baseline:
    """A rate table: `cells` are the feature columns that define a cell. With a `parent`, each
    cell is shrunk toward its parent cell's rate instead of toward 50% (see the docstring)."""

    name: str
    cells: tuple[str, ...]
    parent: tuple[str, ...] | None = None
    by_checkpoint: bool = True  # refit on the training bills open at the scored checkpoint


B1 = Baseline("B1", (), by_checkpoint=False)
B2 = Baseline("B2", ("current_stage", "is_short_session"))
B3 = Baseline(
    "B3",
    ("current_stage", "patron_is_majority", "patron_matches_governor_party", "unified_government"),
    parent=("current_stage",),
)
BASELINES = (B1, B2, B3)
FEATURES = sorted({c for b in BASELINES for c in b.cells})


def training_years(splits_path: Path = SPLITS_YAML) -> list[int]:
    """Session years a production model may learn from: first_training_session up to, not
    including, the one-time test session (invariant 4)."""
    splits = yaml.safe_load(splits_path.read_text())
    return list(range(int(splits["first_training_session"]), int(splits["test_session"])))


def smoothed(k: int, n: int, alpha: float = SMOOTHING_ALPHA) -> float:
    """Additive smoothing: (k + alpha) / (n + 2 alpha)."""
    return (k + alpha) / (n + 2 * alpha)


def cell_counts(train: pl.DataFrame, cells: tuple[str, ...]) -> pl.DataFrame:
    """Per cell: n_bills (bills that were in it while open) and n_enacted (those enacted)."""
    per_bill = train.select("bill_key", *cells, "enacted").unique()
    counts = pl.col("bill_key").len().alias("n_bills"), pl.col("enacted").sum().alias("n_enacted")
    if not cells:
        return per_bill.select(*counts)
    return per_bill.group_by(cells).agg(*counts).sort(cells)


def fit(baseline: Baseline, train: pl.DataFrame) -> pl.DataFrame:
    """The rate table: one row per cell seen in training, with n_bills, n_enacted, p_enacted
    and (for a baseline with a parent) p_parent."""
    rates = cell_counts(train, baseline.cells)
    if baseline.parent is None:
        return rates.with_columns(
            (
                (pl.col("n_enacted") + SMOOTHING_ALPHA) / (pl.col("n_bills") + 2 * SMOOTHING_ALPHA)
            ).alias("p_enacted")
        )
    parent = _parent_rates(baseline, train)
    return rates.join(parent, on=list(baseline.parent), how="left").with_columns(
        _shrunk(pl.col("n_enacted"), pl.col("n_bills")).alias("p_enacted")
    )


def _parent_rates(baseline: Baseline, train: pl.DataFrame) -> pl.DataFrame:
    assert baseline.parent is not None
    parent = cell_counts(train, baseline.parent)
    return parent.select(
        *baseline.parent,
        ((pl.col("n_enacted") + SMOOTHING_ALPHA) / (pl.col("n_bills") + 2 * SMOOTHING_ALPHA)).alias(
            "p_parent"
        ),
    )


def _shrunk(k: pl.Expr, n: pl.Expr) -> pl.Expr:
    """(k + m p_parent) / (n + m) with m = 2 alpha imaginary bills at the parent's rate."""
    m = 2 * SMOOTHING_ALPHA
    return (k + m * pl.col("p_parent")) / (n + m)


def _pooled(baseline: Baseline, train: pl.DataFrame, rows: pl.DataFrame) -> pl.DataFrame:
    """`rows` with `p_pool`, the cell's rate over every training bill ever in it (`fit`), and
    `seen_pool` (False where the cell had no training bills and B3 used its stage's rate)."""
    rates = fit(baseline, train)
    if not baseline.cells:
        return rows.with_columns(
            pl.lit(rates["p_enacted"][0]).alias("p_pool"), pl.lit(True).alias("seen_pool")
        )
    cells = list(baseline.cells)
    out = rows.join(rates.select(*cells, "n_bills", "n_enacted"), on=cells, how="left")
    if baseline.parent is None:
        out = out.with_columns(
            (
                (pl.col("n_enacted") + SMOOTHING_ALPHA) / (pl.col("n_bills") + 2 * SMOOTHING_ALPHA)
            ).alias("p_pool")
        )
    else:
        out = out.join(_parent_rates(baseline, train), on=list(baseline.parent), how="left")
        if out["p_parent"].null_count():
            raise NoCellError(f"{baseline.name}: a row's parent cell has no training bills")
        out = out.with_columns(
            _shrunk(pl.col("n_enacted").fill_null(0), pl.col("n_bills").fill_null(0)).alias(
                "p_pool"
            )
        ).drop("p_parent")
    if out["p_pool"].null_count():
        missing = out.filter(pl.col("p_pool").is_null()).select(cells).unique().sort(cells)
        raise NoCellError(f"{baseline.name}: no training bills in cells {missing.rows()}")
    return out.with_columns(pl.col("n_bills").is_not_null().alias("seen_pool")).drop(
        "n_bills", "n_enacted"
    )


def predict(
    baseline: Baseline, train: pl.DataFrame, rows: pl.DataFrame, checkpoint: str | None = None
) -> pl.DataFrame:
    """`rows` with `p` (the baseline's forecast, fitted on `train` only) and `seen_cell`.

    With a `checkpoint`, B2 and B3 use the training bills open at that same checkpoint: of the
    bills at stage 0 on crossover eve in earlier sessions, the share enacted. The pooled rate
    counts every bill ever in the cell, which is the wrong population there: most bills pass
    stage 0 quickly, but the ones still at stage 0 on crossover eve nearly all die.

    Each checkpoint rate gets two imaginary bills at a prior rate, (k + 2 prior) / (n + 2):
    - B2: the prior is the cell's pooled rate;
    - B3: the prior is its stage's rate at the same checkpoint, which in turn gets two
      imaginary bills at the stage's pooled rate. A regime never seen at the checkpoint (2020's
      unified government) then gets its stage's checkpoint rate, not a pooled rate.
    `seen_cell` is False where the cell had no training bills at the checkpoint. B1 stays one
    rate for everything (by definition).
    """
    if checkpoint is None or not baseline.by_checkpoint:
        return _pooled(baseline, train, rows).rename({"p_pool": "p", "seen_pool": "seen_cell"})
    at = train.filter(pl.col(f"is_{checkpoint}"))
    m = 2 * SMOOTHING_ALPHA

    def shrink(frame: pl.DataFrame, cells: tuple[str, ...], prior: str, out: str) -> pl.DataFrame:
        counts = cell_counts(at, cells)
        return (
            frame.join(counts, on=list(cells), how="left")
            .with_columns(
                (
                    (pl.col("n_enacted").fill_null(0) + m * pl.col(prior))
                    / (pl.col("n_bills").fill_null(0) + m)
                ).alias(out),
                pl.col("n_bills").is_not_null().alias("seen_cell"),
            )
            .drop("n_bills", "n_enacted")
        )

    if baseline.parent is None:
        prior = _pooled(baseline, train, rows).drop("seen_pool")
    else:
        prior = rows.join(_parent_rates(baseline, train), on=list(baseline.parent), how="left")
        if prior["p_parent"].null_count():
            raise NoCellError(f"{baseline.name}: a row's parent cell has no training bills")
        prior = shrink(prior, baseline.parent, "p_parent", "p_pool").drop("p_parent", "seen_cell")
    return shrink(prior, baseline.cells, "p_pool", "p").drop("p_pool")


def score_fold(con: duckdb.DuckDBPyConnection, fold: Fold) -> list[dict[str, object]]:
    """Fit every baseline on the fold's training sessions (B2 and B3 at the same checkpoint, see
    `predict`) and score it at each checkpoint of the fold's session. Each open bill counts once
    per checkpoint."""
    train = fold_frame(con, fold.train_years, FEATURES)
    flags = [f"is_{c}" for c in CHECKPOINTS]
    target = fold_frame(con, [fold.target_year], FEATURES).filter(pl.any_horizontal(flags))
    results = []
    for checkpoint in CHECKPOINTS:
        rows = target.filter(pl.col(f"is_{checkpoint}"))
        y = rows["enacted"].to_list()
        for baseline in BASELINES:
            scored = predict(baseline, train, rows, checkpoint)
            p = scored["p"].to_list()
            results.append({
                "fold": fold.target_year,
                "label_source": fold.label_source,
                "checkpoint": checkpoint,
                "model": baseline.name,
                "n_bills": len(y),
                "base_rate": sum(y) / len(y),
                "brier": metrics.brier(p, y),
                "log_loss": metrics.log_loss(p, y),
                "auc": metrics.auc(p, y),
                "n_unseen_cell": int((~scored["seen_cell"]).sum()),
            })  # fmt: skip
    return results


def backtest(con: duckdb.DuckDBPyConnection) -> pl.DataFrame:
    """Every baseline, on every backtest fold, at every checkpoint."""
    rows = [r for fold in backtest_folds(load_splits()) for r in score_fold(con, fold)]
    return pl.DataFrame(rows).sort("checkpoint", "fold", "model")


def summarize(results: pl.DataFrame) -> pl.DataFrame:
    """Mean over the folds per checkpoint and baseline (each fold counts once, as in model
    selection, D-06), with the Brier skill score against B1."""
    ref = results.filter(pl.col("model") == "B1").select(
        "fold", "checkpoint", pl.col("brier").alias("brier_b1")
    )
    return (
        results.join(ref, on=["fold", "checkpoint"])
        .with_columns((1 - pl.col("brier") / pl.col("brier_b1")).alias("bss_vs_b1"))
        .group_by("checkpoint", "model")
        .agg(
            pl.col("brier").mean(),
            pl.col("log_loss").mean(),
            pl.col("auc").mean(),
            pl.col("bss_vs_b1").mean(),
            pl.col("n_bills").sum(),
        )
        .with_columns(pl.col("checkpoint").replace_strict(
            {c: i for i, c in enumerate(CHECKPOINTS)}, return_dtype=pl.Int32).alias("_order"))
        .sort("_order", "model")
        .drop("_order")
    )  # fmt: skip


def _fmt(v: object, digits: int = 4) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.{digits}f}"
    return str(v)


def _table(frame: pl.DataFrame, digits: dict[str, int]) -> list[str]:
    lines = ["| " + " | ".join(frame.columns) + " |", "|" + "---|" * len(frame.columns)]
    for row in frame.iter_rows(named=True):
        lines.append("| " + " | ".join(_fmt(row[c], digits.get(c, 4)) for c in frame.columns)
                     + " |")  # fmt: skip
    return lines


def render_report(results: pl.DataFrame) -> str:
    """The backtest as Markdown: the summary, then every fold."""
    digits = {"base_rate": 3}
    lines = [
        "# Baseline backtest",
        "",
        "Written by `uv run python -m model.baselines --backtest`; do not edit by hand.",
        "",
        "Each fold fits B1, B2 and B3 on the sessions before it and scores the fold's session at",
        "four checkpoints, counting each bill still open there once (D-10, D-54). The 2026 test",
        "session is not read (D-06). **Folds 2019-2022 are scored on LegiScan-sourced labels**;",
        "2023-2025 on LIS labels (D-05).",
        "",
        "- Brier score and log loss: lower is better. AUC: chance an enacted bill outranks a",
        "  failed one (B1 is constant, so 0.5).",
        "- Brier skill vs B1: 1 - Brier / Brier of B1, above 0 beats B1.",
        "- B2 and B3 are fitted on the training bills open at the same checkpoint, shrunk toward",
        "  the cell's rate over all training bills; B1 is one rate for every bill.",
        "- `n_unseen_cell`: bills whose cell had no training bills open at that checkpoint, so",
        "  they got the cell's rate over all training bills (or, for a B3 cell never seen at all,",
        "  its stage's rate: no session before 2020 had unified government, and 2022's House had",
        "  two new cells).",
        "",
        "## Mean over the seven folds",
        "",
        *_table(summarize(results), digits),
        "",
        "## Every fold",
        "",
    ]
    for checkpoint in CHECKPOINTS:
        part = results.filter(pl.col("checkpoint") == checkpoint).drop("checkpoint")
        lines += [f"### {checkpoint}", "", *_table(part, digits), ""]
    return "\n".join(lines)


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def write_backtest(results: pl.DataFrame, out_dir: Path = REPORT_DIR) -> None:
    """The fold results as CSV (rounded to 6 places, so reruns are byte-identical) and the
    Markdown report."""
    rounded = results.with_columns(pl.col(pl.Float64).round(6))
    _write_atomic(out_dir / "baselines.csv", rounded.write_csv())
    _write_atomic(out_dir / "baselines.md", render_report(results))


@dataclass(frozen=True)
class Rate:
    """One cell of Baseline 2."""

    is_short_session: bool
    current_stage: int
    n_bills: int
    n_enacted: int
    p_enacted: float


def fit_baseline2(con: duckdb.DuckDBPyConnection, years: list[int]) -> list[Rate]:
    """Baseline 2 fitted on `years`, for the live skeleton (D-51). Every one of the 8 cells must
    have data."""
    rates = fit(B2, fold_frame(con, years, FEATURES))
    out = [
        Rate(bool(short), int(stage), int(n), int(k), float(p))
        for stage, short, n, k, p in rates.select(
            "current_stage", "is_short_session", "n_bills", "n_enacted", "p_enacted"
        ).iter_rows()
    ]
    cells = {(r.is_short_session, r.current_stage) for r in out}
    missing = {(s, g) for s in (False, True) for g in STAGES} - cells
    if missing:
        raise ValueError(f"Baseline 2 has no training bills for cells {sorted(missing)}")
    return sorted(out, key=lambda r: (r.is_short_session, r.current_stage))


def write_rates(rates: list[Rate], path: Path = BASELINE2_CSV) -> None:
    """Write the table atomically, sorted, so the same inputs give byte-identical output."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["is_short_session", "current_stage", "n_bills", "n_enacted", "p_enacted"])
        for r in sorted(rates, key=lambda r: (r.is_short_session, r.current_stage)):
            w.writerow([str(r.is_short_session).lower(), r.current_stage, r.n_bills,
                        r.n_enacted, f"{r.p_enacted:.6f}"])  # fmt: skip
    tmp.replace(path)


def load_rates(path: Path = BASELINE2_CSV) -> dict[tuple[bool, int], float]:
    """The table as {(is_short_session, current_stage): p_enacted}."""
    with path.open() as f:
        return {
            (row["is_short_session"] == "true", int(row["current_stage"])): float(row["p_enacted"])
            for row in csv.DictReader(f)
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fit", action="store_true", help="fit Baseline 2 and write the CSV")
    parser.add_argument(
        "--backtest", action="store_true", help="score B1-B3 on every fold, write reports/backtest/"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not (args.fit or args.backtest):
        parser.error("nothing to do; pass --fit or --backtest")
    if args.backtest:
        with duckdb.connect(str(DB_PATH), read_only=True) as con:
            results = backtest(con)
        write_backtest(results)
        for row in summarize(results).iter_rows(named=True):
            log.info(
                "event=baseline_backtest checkpoint=%s model=%s brier=%.4f log_loss=%.4f "
                "n_bills=%d", row["checkpoint"], row["model"], row["brier"], row["log_loss"],
                row["n_bills"],
            )  # fmt: skip
        log.info("event=baseline_backtest_written dir=%s rows=%d", REPORT_DIR, results.height)
        if not args.fit:
            return 0
    years = training_years()
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        rates = fit_baseline2(con, years)
    write_rates(rates)
    for r in rates:
        log.info(
            "event=baseline2_cell is_short_session=%s current_stage=%d n_bills=%d n_enacted=%d "
            "p_enacted=%.4f", r.is_short_session, r.current_stage, r.n_bills, r.n_enacted,
            r.p_enacted,
        )  # fmt: skip
    log.info("event=baseline2_written path=%s years=%d-%d", BASELINE2_CSV, years[0], years[-1])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
