"""Stage models (D-55): one model per milestone transition, chosen on the backtest folds.

    python -m model.train search --kind linear              # the logistic grid, all stages
    python -m model.train search --kind tree --stage 1      # the LightGBM search for P1
    python -m model.train select                            # pick per stage, write the report
    python -m model.train --final --version v1.0.0          # the freeze (model/frozen.py)

**Two model types per stage** (docs/MODEL_CARD.md §1):
- **A, L2 logistic regression** on the `LinearEncoder` design (standardized numbers with
  missing indicators, one-hot categories, regime interactions). The strength C and the
  recency half-life are chosen from small grids.
- **B, LightGBM** on the raw features. Its number of trees is set by early stopping on an inner
  time split: fit on the training sessions but the last, stop when the last training session's
  log loss stops improving, then refit on all training sessions with that many trees. The
  fold's own session is never used for stopping. Settings are deterministic (fixed seed and
  threads, `deterministic=True`).

**How a configuration is judged.** For each fold S (2019-2025) a configuration is fitted on
the sessions before S and predicts every row of S that the stage model covers (rows below stage
j whose bill reached M_{j-1}, each bill-day weighted the same). Its score is the mean over the
seven folds of that log loss; each fold counts once. The 2026 test session is never read
(model/splits.py).

**Why min_data_in_leaf is large.** A bill contributes one row per open day, and its days are
nearly copies of each other, so 500 rows in a leaf may be only a few bills. Leaves need many
rows to stand for many bills.

Results are appended as they finish to data/_local/backtest/search/stage{j}.jsonl (one line per
configuration and fold), so an interrupted search resumes where it stopped.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import logging
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import duckdb
import numpy as np
import polars as pl
from sklearn.linear_model import LogisticRegression

from ingest.build_warehouse import DB_PATH
from model import matrix as mx
from model import metrics
from model.splits import Fold, backtest_folds, fold_frame, load_splits

REPO_ROOT = Path(__file__).resolve().parents[1]
WORK_DIR = REPO_ROOT / "data" / "_local" / "backtest"
SEARCH_DIR = WORK_DIR / "search"
SEED = 2027
NUM_THREADS = 8  # fixed: LightGBM's results can depend on the thread count
HALF_LIVES: tuple[float | None, ...] = (1.0, 2.0, 4.0, 8.0, None)  # None = infinity
LINEAR_C = (0.0001, 0.001, 0.01, 0.1, 1.0)  # smaller C added while the edge kept winning (P3-P4)
TREE_GRID = {
    "num_leaves": (15, 31, 63, 127),
    "learning_rate": (0.03, 0.05, 0.1),
    "min_data_in_leaf": (200, 1000, 3000),
    "feature_fraction": (0.6, 0.8, 1.0),
    "lambda_l2": (0.0, 1.0, 10.0),
    "bagging_fraction": (0.7, 1.0),
}
MAX_TREE_CONFIGS = 40  # the plan's limit per stage

log = logging.getLogger("model.train")


@dataclass(frozen=True)
class LinearConfig:
    C: float = 1.0
    half_life: float | None = None
    congestion: bool = False
    kind: str = "linear"


@dataclass(frozen=True)
class TreeConfig:
    num_leaves: int = 31
    learning_rate: float = 0.05
    min_data_in_leaf: int = 1000
    feature_fraction: float = 0.8
    lambda_l2: float = 1.0
    bagging_fraction: float = 1.0
    half_life: float | None = None
    congestion: bool = False
    max_rounds: int = 3000
    early_stopping: int = 50
    monotone_increasing: tuple[str, ...] = ()
    kind: str = "tree"


Config = LinearConfig | TreeConfig


def config_id(cfg: Config) -> str:
    """A short, stable name for a configuration (hash of its settings)."""
    blob = json.dumps(asdict(cfg), sort_keys=True)
    return f"{cfg.kind}-{hashlib.sha256(blob.encode()).hexdigest()[:10]}"


def config_from_dict(d: dict) -> Config:
    d = dict(d)
    if d["kind"] == "linear":
        return LinearConfig(**d)
    d["monotone_increasing"] = tuple(d.get("monotone_increasing", ()))
    return TreeConfig(**d)


def _import_lightgbm():
    try:
        import lightgbm
    except OSError as e:  # macOS without the OpenMP runtime
        raise RuntimeError(
            "LightGBM could not load its OpenMP runtime (libomp). On a Mac without it, point "
            "DYLD_LIBRARY_PATH at scikit-learn's bundled copy "
            "(.venv/lib/python3.12/site-packages/sklearn/.dylibs) and run the venv's python "
            "directly, because `uv run` drops DYLD_* variables (D-55)"
        ) from e
    return lightgbm


@dataclass
class FittedStage:
    """One fitted stage model: its encoder and estimator, and how to predict."""

    j: int
    cfg: Config
    features: list[mx.Feature]
    encoder: mx.LinearEncoder | mx.TreeEncoder
    estimator: object
    n_trees: int | None = None
    info: dict = field(default_factory=dict)

    def predict(self, frame: pl.DataFrame) -> np.ndarray:
        x = self.encoder.transform(frame)
        if isinstance(self.cfg, LinearConfig):
            return self.estimator.predict_proba(x)[:, 1]
        return self.estimator.predict(x, num_iteration=self.n_trees)

    def logit_contributions(self, frame: pl.DataFrame) -> tuple[np.ndarray, list[str]]:
        """Each column's additive contribution to the log-odds, relative to the training
        average: coef × (x - mean) for the linear model (x is standardized, so the mean is 0),
        TreeSHAP values for LightGBM (`pred_contrib`, exact for trees)."""
        x = self.encoder.transform(frame)
        if isinstance(self.cfg, LinearConfig):
            return x * self.estimator.coef_[0], list(self.encoder.columns)
        contrib = self.estimator.predict(x, num_iteration=self.n_trees, pred_contrib=True)
        return contrib[:, :-1], list(self.encoder.columns)


def fit_stage(
    train: pl.DataFrame,
    j: int,
    cfg: Config,
    target_year: int,
    features: list[mx.Feature],
    n_trees: int | None = None,
) -> FittedStage:
    """Fit stage model j on `train` (the sessions before `target_year`). A tree model takes its
    number of trees from early stopping unless `n_trees` is given."""
    rows = mx.stage_rows(train, j)
    y = rows["y"].to_numpy()
    w = mx.row_weights(rows, target_year, cfg.half_life)
    if isinstance(cfg, LinearConfig):
        enc = mx.LinearEncoder(features).fit(rows)
        # alpha = 1/C is the L2 penalty's strength (scikit-learn 1.10 renamed it; same fit)
        est = LogisticRegression(alpha=1 / cfg.C, max_iter=5000, tol=1e-6)
        est.fit(enc.transform(rows), y, sample_weight=w)
        return FittedStage(j, cfg, features, enc, est, info={"n_iter": int(est.n_iter_[0])})
    return _fit_tree(rows, j, cfg, target_year, features, n_trees)


def _tree_params(cfg: TreeConfig, enc: mx.TreeEncoder) -> dict:
    params = {
        "objective": "binary",
        "learning_rate": cfg.learning_rate,
        "num_leaves": cfg.num_leaves,
        "min_data_in_leaf": cfg.min_data_in_leaf,
        "feature_fraction": cfg.feature_fraction,
        "lambda_l2": cfg.lambda_l2,
        "bagging_fraction": cfg.bagging_fraction,
        "bagging_freq": 1 if cfg.bagging_fraction < 1 else 0,
        "deterministic": True,
        "force_col_wise": True,
        "num_threads": NUM_THREADS,
        "seed": SEED,
        "verbose": -1,
    }
    if cfg.monotone_increasing:
        params["monotone_constraints"] = [
            1 if name in cfg.monotone_increasing else 0 for name in enc.columns
        ]
    return params


def _fit_tree(
    rows: pl.DataFrame,
    j: int,
    cfg: TreeConfig,
    target_year: int,
    features: list[mx.Feature],
    n_trees: int | None = None,
) -> FittedStage:
    lgb = _import_lightgbm()
    if n_trees is not None:
        enc = mx.TreeEncoder(features).fit(rows)
        dall = lgb.Dataset(
            enc.transform(rows), rows["y"].to_numpy(),
            weight=mx.row_weights(rows, target_year, cfg.half_life),
            categorical_feature=enc.categorical, free_raw_data=True,
        )  # fmt: skip
        booster = lgb.train(_tree_params(cfg, enc), dall, num_boost_round=n_trees)
        return FittedStage(j, cfg, features, enc, booster, n_trees=n_trees,
                           info={"n_trees": n_trees})  # fmt: skip
    last = int(rows["session_year"].max())
    inner_fit = rows.filter(pl.col("session_year") < last)
    inner_val = rows.filter(pl.col("session_year") == last)
    # 1. inner time split: the number of trees comes from the last training session
    enc = mx.TreeEncoder(features).fit(inner_fit)
    params = _tree_params(cfg, enc)
    dfit = lgb.Dataset(
        enc.transform(inner_fit), inner_fit["y"].to_numpy(),
        weight=mx.row_weights(inner_fit, last, cfg.half_life),
        categorical_feature=enc.categorical, free_raw_data=True,
    )  # fmt: skip
    dval = lgb.Dataset(enc.transform(inner_val), inner_val["y"].to_numpy(), reference=dfit)
    inner = lgb.train(
        params, dfit, num_boost_round=cfg.max_rounds, valid_sets=[dval],
        callbacks=[lgb.early_stopping(cfg.early_stopping, verbose=False)],
    )  # fmt: skip
    n_trees = max(1, inner.best_iteration)
    # 2. refit on every training session with that many trees
    enc = mx.TreeEncoder(features).fit(rows)
    dall = lgb.Dataset(
        enc.transform(rows), rows["y"].to_numpy(),
        weight=mx.row_weights(rows, target_year, cfg.half_life),
        categorical_feature=enc.categorical, free_raw_data=True,
    )  # fmt: skip
    booster = lgb.train(_tree_params(cfg, enc), dall, num_boost_round=n_trees)
    return FittedStage(j, cfg, features, enc, booster, n_trees=n_trees,
                       info={"n_trees": n_trees, "inner_best_logloss":
                             float(inner.best_score["valid_0"]["binary_logloss"])})  # fmt: skip


# ---------------------------------------------------------------------------------------------
# The backtest frame and per-fold scoring


def load_frame(con: duckdb.DuckDBPyConnection) -> pl.DataFrame:
    """Every forecast row of 2016-2025 with all active features and the congestion ratio
    (the test session is refused by fold_frame)."""
    splits = load_splits()
    years = list(range(splits.first_training_session, splits.test_session))
    feats = [f.name for f in mx.active_features()]
    return mx.add_congestion(fold_frame(con, years, feats, splits))


def features_for(cfg: Config) -> list[mx.Feature]:
    return mx.active_features(congestion=cfg.congestion)


def score_fold(frame: pl.DataFrame, fold: Fold, j: int, cfg: Config) -> tuple[dict, pl.DataFrame]:
    """Fit on the fold's training sessions, predict the fold's session. Returns the stage-level
    scores (on rows the stage model covers) and the predictions for every row of the fold's
    session below stage j (the headline needs them for bills that may never reach M_{j-1})."""
    train = frame.filter(pl.col("session_year").is_in(fold.train_years))
    in_target = (pl.col("session_year") == fold.target_year) & (pl.col("current_stage") < j)
    target = frame.filter(in_target)
    t0 = time.time()
    model = fit_stage(train, j, cfg, fold.target_year, features_for(cfg))
    p = model.predict(target)
    preds = target.select("bill_key", "snapshot_date", "final_stage").with_columns(
        pl.Series("p", p)
    )
    covered = preds.filter(pl.col("final_stage") >= j - 1)
    y = (covered["final_stage"] >= j).cast(pl.Int8).to_numpy()
    pc = covered["p"].to_numpy()
    result = {
        "stage": j, "config_id": config_id(cfg), "config": asdict(cfg),
        "fold": fold.target_year, "label_source": fold.label_source,
        "n_rows": covered.height, "n_bills": covered["bill_key"].n_unique(),
        "log_loss": metrics.log_loss(pc, y), "brier": metrics.brier(pc, y),
        "auc": metrics.auc(pc, y), "seconds": round(time.time() - t0, 2), **model.info,
    }  # fmt: skip
    return result, preds.select("bill_key", "snapshot_date", "p")


FINGERPRINT = WORK_DIR / "fingerprint.json"
EXTRA_COLUMNS = ("is_carryover", "cluster")
SPLITS_FILE = REPO_ROOT / "config" / "splits.yaml"
# Frames already checked, by id. The frame itself is kept, so its id cannot be reused by a new
# frame after the old one is freed (an id-only memo would then skip the new frame's check).
_checked: dict[int, pl.DataFrame] = {}


def write_atomic(path: Path, text: str) -> None:
    """Write to a temporary file, then rename, so a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def data_fingerprint(frame: pl.DataFrame) -> dict:
    """What the cached search results and predictions were computed from: the frame's rows (an
    order-free sum of row hashes), the feature list and the split configuration."""
    features = [(f.name, f.kind) for f in mx.active_features(congestion=True)]
    # Only the columns `load_frame` makes: the backtest joins per-bill attributes (carryover,
    # companion cluster) that do not change what the cached predictions were computed from.
    frame = frame.drop(EXTRA_COLUMNS, strict=False)
    row_hash = int(frame.hash_rows(seed=0).cast(pl.UInt64).sum()) % 2**64
    return {
        "rows": frame.height,
        "columns": sorted(frame.columns),
        "row_hash": row_hash,
        "features": hashlib.sha256(json.dumps(features).encode()).hexdigest()[:16],
        "splits": hashlib.sha256(SPLITS_FILE.read_bytes()).hexdigest()[:16],
        "polars": pl.__version__,
    }


def check_cache(frame: pl.DataFrame) -> None:
    """Refuse to mix cached results from different data. The first run records the
    fingerprint; a later run on other data (a warehouse rebuild, a feature change) stops and
    asks for the cache to be moved aside, so a fix always reaches the numbers."""
    if _checked.get(id(frame)) is frame:
        return
    current = data_fingerprint(frame)
    if FINGERPRINT.exists():
        stored = json.loads(FINGERPRINT.read_text())
        if stored != current:
            changed = sorted(k for k in current if stored.get(k) != current[k])
            raise RuntimeError(
                f"the cached results in {WORK_DIR} were computed from other data (changed: "
                f"{changed}). Move that directory aside and rerun the searches."
            )
    else:
        write_atomic(FINGERPRINT, json.dumps(current, indent=2, sort_keys=True) + "\n")
    _checked[id(frame)] = frame


def _done(path: Path) -> set[tuple[str, int]]:
    if not path.exists():
        return set()
    return {(r["config_id"], r["fold"]) for r in map(json.loads, path.read_text().splitlines())}


def run_configs(
    frame: pl.DataFrame, j: int, configs: list[Config], folds: list[Fold] | None = None
) -> None:
    """Score each configuration on every fold, appending one JSON line per (config, fold)
    to the stage's search file, skipping pairs already there."""
    folds = folds or backtest_folds()
    check_cache(frame)
    path = SEARCH_DIR / f"stage{j}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    done = _done(path)
    for cfg in configs:
        for fold in folds:
            if (config_id(cfg), fold.target_year) in done:
                continue
            result, _ = score_fold(frame, fold, j, cfg)
            with path.open("a") as f:
                f.write(json.dumps(result, sort_keys=True) + "\n")
            log.info(
                "event=stage_fold stage=%d config=%s fold=%d log_loss=%.5f seconds=%.1f",
                j, result["config_id"], fold.target_year, result["log_loss"], result["seconds"],
            )  # fmt: skip


def linear_grid() -> list[LinearConfig]:
    """Every strength C with every half-life (25 configurations), without congestion; the
    congestion ratio is then tried on each stage's best (`--kind congestion`)."""
    return [LinearConfig(C=c, half_life=h) for h in HALF_LIVES for c in LINEAR_C]


def tree_sample(n: int, half_life: float | None) -> list[TreeConfig]:
    """`n` configurations drawn without replacement from TREE_GRID with a fixed seed."""
    if n > MAX_TREE_CONFIGS:
        raise ValueError(f"at most {MAX_TREE_CONFIGS} tree configurations per stage")
    keys = sorted(TREE_GRID)
    combos = list(itertools.product(*(TREE_GRID[k] for k in keys)))
    picks = np.random.default_rng(SEED).choice(len(combos), size=n, replace=False)
    return [TreeConfig(**dict(zip(keys, combos[i], strict=True)), half_life=half_life)
            for i in sorted(picks)]  # fmt: skip


def read_search(j: int) -> pl.DataFrame:
    path = SEARCH_DIR / f"stage{j}.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    return pl.DataFrame(
        [
            {
                k: r[k]
                for k in ("config_id", "fold", "log_loss", "brier", "auc", "n_rows", "n_bills")
            }
            | {"kind": r["config"]["kind"], "config": json.dumps(r["config"], sort_keys=True)}
            for r in rows
        ]  # fmt: skip
    )


def ranking(j: int, n_folds: int = 7) -> pl.DataFrame:
    """Configurations scored on every fold, ranked by mean fold log loss (each fold once)."""
    return (
        read_search(j)
        .group_by("config_id", "kind", "config")
        .agg(
            pl.col("log_loss").mean().alias("mean_log_loss"),
            pl.col("brier").mean().alias("mean_brier"),
            pl.col("auc").mean().alias("mean_auc"),
            pl.len().alias("n_folds"),
        )
        .filter(pl.col("n_folds") == n_folds)
        .sort("mean_log_loss", "config_id")
    )


OOF_DIR = WORK_DIR / "oof"
SELECTED = REPO_ROOT / "model" / "selected_config.json"
SELECTION_REPORT = REPO_ROOT / "reports" / "backtest" / "model_selection.md"


def oof_predictions(frame: pl.DataFrame, j: int, cfg: Config) -> pl.DataFrame:
    """Out-of-fold predictions of stage model j under `cfg`: every fold's session rows below
    stage j, predicted by the model fitted on the sessions before it. Cached by config."""
    check_cache(frame)
    path = OOF_DIR / f"{config_id(cfg)}_stage{j}.parquet"
    if path.exists():
        return pl.read_parquet(path)
    parts = []
    for fold in backtest_folds():
        _, preds = score_fold(frame, fold, j, cfg)
        parts.append(preds.with_columns(pl.lit(fold.target_year).alias("fold")))
    out = pl.concat(parts).with_columns(pl.lit(j).alias("stage"))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    out.write_parquet(tmp)
    tmp.replace(path)
    return out


def blend(p_linear: np.ndarray, p_tree: np.ndarray) -> np.ndarray:
    """The average of the two models in log-odds (option C)."""
    z = (_logit(p_linear) + _logit(p_tree)) / 2
    return 1 / (1 + np.exp(-z))


def _logit(p: np.ndarray) -> np.ndarray:
    q = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(q / (1 - q))


def fold_log_loss(preds: pl.DataFrame, frame: pl.DataFrame, j: int, column: str) -> dict:
    """Stage-level log loss per fold on the rows stage model j covers."""
    covered = preds.join(
        frame.select("bill_key", "snapshot_date", "final_stage"), on=["bill_key", "snapshot_date"]
    ).filter(pl.col("final_stage") >= j - 1)
    out = {}
    for (fold,), part in covered.group_by("fold", maintain_order=True):
        y = (part["final_stage"] >= j).cast(pl.Int8).to_numpy()
        out[int(fold)] = metrics.log_loss(part[column].to_numpy(), y)
    return dict(sorted(out.items()))


# One step past each edge of TREE_GRID, for a best configuration that sits on an edge.
EDGE_STEPS = {
    "num_leaves": {min(TREE_GRID["num_leaves"]): 7},
    "feature_fraction": {min(TREE_GRID["feature_fraction"]): 0.4},
    "min_data_in_leaf": {max(TREE_GRID["min_data_in_leaf"]): 10000,
                         min(TREE_GRID["min_data_in_leaf"]): 50},
    "learning_rate": {min(TREE_GRID["learning_rate"]): 0.015},
}  # fmt: skip


def edge_variants(base: TreeConfig) -> list[TreeConfig]:
    """The best tree with each edge parameter moved one step outward, then all moves together,
    so a grid that was too narrow shows up as a better score past its edge."""
    moves = {k: steps[getattr(base, k)] for k, steps in EDGE_STEPS.items()
             if getattr(base, k) in steps}  # fmt: skip
    out = [TreeConfig(**(asdict(base) | {k: v})) for k, v in moves.items()]
    if len(moves) > 1:
        out.append(TreeConfig(**(asdict(base) | moves)))
    return out


def best_config(j: int, kind: str, congestion: bool | None = None) -> Config | None:
    ranked = ranking(j).filter(pl.col("kind") == kind)
    if congestion is not None:
        flag = '"congestion": true'
        ranked = ranked.filter(pl.col("config").str.contains(flag) == congestion)
    if not ranked.height:
        return None
    return config_from_dict(json.loads(ranked.row(0, named=True)["config"]))


# An optional feature (today only the congestion ratio) is kept only when it lowers the mean
# fold log loss by at least this much. Smaller gains are within the noise of seven folds, and an
# unneeded input is one more thing to compute live and to explain (the owner's rule, D-55).
MIN_OPTIONAL_GAIN = 0.0005


def keep_optional(mean_without: float, mean_with: float) -> bool:
    """Whether the configuration with the optional feature replaces the one without it."""
    return mean_without - mean_with >= MIN_OPTIONAL_GAIN


CHOICE_ORDER = ("linear", "tree", "blend")  # on a tie, the simpler model wins


def choose(means: dict[str, float]) -> str:
    """The stage's model: the lowest mean fold log loss among linear, tree and blend. The same
    rule for every stage, P4 included (D-08 as amended): the blend is chosen only when it beats
    both models on their own, so a tie goes to the single model (linear before tree)."""
    return min(means, key=lambda k: (means[k], CHOICE_ORDER.index(k)))


def select(frame: pl.DataFrame) -> dict:
    """Per stage: the best linear and the best tree configuration by mean fold log loss
    (congestion kept only when it gains MIN_OPTIONAL_GAIN over the best configuration without
    it), their blend, and the choice by `choose`."""
    chosen: dict = {"stages": {}}
    lines = [
        "# Stage-model selection",
        "",
        "Written by `python -m model.train select`; do not edit by hand. Scores are stage-level",
        "log loss on the rows each stage model covers, out of fold, mean over the folds",
        "2019-2025 (each fold once; folds 2019-2022 are scored on LegiScan-sourced labels).",
        "The 2026 test session is not read.",
        "",
        "Rules (D-08 as amended, D-55): the congestion ratio is kept only when it lowers the",
        f"mean by at least {MIN_OPTIONAL_GAIN} against the best configuration without it; every",
        "stage, P4 included, takes the lowest mean, so the blend wins only when it beats both.",
        "",
    ]
    for j in mx.STAGE_MODELS:
        cands: dict[str, Config] = {}
        gains: list[str] = []
        for kind in ("linear", "tree"):
            plain, with_c = best_config(j, kind, False), best_config(j, kind, True)
            ranked = {c: ranking(j).filter(pl.col("config_id") == config_id(c))["mean_log_loss"][0]
                      for c in (plain, with_c) if c is not None}  # fmt: skip
            if plain is None:
                if with_c is not None:
                    cands[kind] = with_c
            elif with_c is not None and keep_optional(ranked[plain], ranked[with_c]):
                cands[kind] = with_c
            else:
                cands[kind] = plain
            if plain is not None and with_c is not None:
                kept = "kept" if cands[kind] is with_c else "dropped"
                gains.append(f"{kind} {ranked[plain] - ranked[with_c]:+.5f} ({kept})")
        preds = {k: oof_predictions(frame, j, c) for k, c in cands.items()}
        scores = {k: fold_log_loss(preds[k], frame, j, "p") for k in preds}
        if {"linear", "tree"} <= preds.keys():
            both = preds["linear"].join(
                preds["tree"].select("bill_key", "snapshot_date", pl.col("p").alias("p_tree")),
                on=["bill_key", "snapshot_date"],
            )
            both = both.with_columns(
                pl.Series("p_blend", blend(both["p"].to_numpy(), both["p_tree"].to_numpy()))
            )
            scores["blend"] = fold_log_loss(both, frame, j, "p_blend")
        means = {k: float(np.mean(list(v.values()))) for k, v in scores.items()}
        pick = choose(means)
        chosen["stages"][str(j)] = {
            "choice": pick,
            "linear": asdict(cands["linear"]) if "linear" in cands else None,
            "tree": asdict(cands["tree"]) if "tree" in cands else None,
            "mean_log_loss": means,
            "fold_log_loss": {k: {str(f): v for f, v in s.items()} for k, s in scores.items()},
        }
        lines += [f"## P{j}", "", "| model | " + " | ".join(str(f) for f in range(2019, 2026))
                  + " | mean |", "|---|" + "---:|" * 8]  # fmt: skip
        for k in sorted(scores):
            row = " | ".join(f"{scores[k][f]:.4f}" for f in range(2019, 2026))
            mark = " (chosen)" if k == pick else ""
            lines.append(f"| {k}{mark} | {row} | {means[k]:.4f} |")
        if gains:
            lines.append("\n- congestion gain in mean log loss: " + "; ".join(gains))
        for k in ("linear", "tree"):
            if k in cands:
                lines.append(f"\n- {k}: `{json.dumps(asdict(cands[k]), sort_keys=True)}`")
        lines.append("")
    write_atomic(SELECTED, json.dumps(chosen, indent=2, sort_keys=True) + "\n")
    SELECTION_REPORT.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(SELECTION_REPORT, "\n".join(lines))
    return chosen


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument(
        "--kind",
        choices=("linear", "tree", "tree-halflife", "congestion", "tree-edge"),
        required=True,
    )
    s.add_argument("--stage", type=int, action="append", help="default: all four")
    s.add_argument("--n", type=int, default=30, help="tree configurations per stage")
    sub.add_parser("select")
    f = sub.add_parser("final", help="fit on 2016-2026 and freeze (model/frozen.py)")
    f.add_argument("--version", required=True, help="vMAJOR.MINOR.PATCH, e.g. v1.0.0")
    f.add_argument("--out", type=Path, help="default: model/artifacts/frozen/<version>")
    f.add_argument("--allow-dirty", action="store_true",
                   help="trial freeze, uncommitted tree; refused in the frozen folder")  # fmt: skip
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--final"]:  # the spelling in the owner's instructions
        argv[0] = "final"
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.cmd == "final":
        from model import frozen

        out = args.out or frozen.folder(args.version)
        with duckdb.connect(str(DB_PATH), read_only=True) as con:
            frozen.freeze(out, args.version, con, allow_dirty=args.allow_dirty)
        print(json.dumps(frozen.verify_parity(out), indent=1, sort_keys=True))
        return 0
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        frame = load_frame(con)
    if args.cmd == "select":
        select(frame)
        return 0
    stages = args.stage or list(mx.STAGE_MODELS)
    for j in stages:
        if args.kind == "linear":
            run_configs(frame, j, linear_grid())
        elif args.kind == "congestion":  # each model type's best, with the congestion ratio
            ranked = ranking(j).filter(~pl.col("config").str.contains('"congestion": true'))
            for kind in ("linear", "tree"):
                rows = ranked.filter(pl.col("kind") == kind)
                if rows.height:
                    best = config_from_dict(json.loads(rows.row(0, named=True)["config"]))
                    run_configs(frame, j, [type(best)(**(asdict(best) | {"congestion": True}))])
        elif args.kind == "tree":
            best_linear = ranking(j).filter(pl.col("kind") == "linear").row(0, named=True)
            half_life = json.loads(best_linear["config"])["half_life"]
            run_configs(frame, j, tree_sample(args.n, half_life))
        elif args.kind == "tree-edge":
            base = best_config(j, "tree", congestion=False)
            variants = edge_variants(base)
            tried = set(read_search(j).filter(pl.col("kind") == "tree")["config_id"].to_list())
            new = [c for c in variants if config_id(c) not in tried]
            if len(tried) + len(new) > MAX_TREE_CONFIGS:
                raise SystemExit(
                    f"stage {j}: {len(tried)} tree configurations tried; {len(new)} more "
                    f"would pass the limit of {MAX_TREE_CONFIGS}"
                )
            log.info("event=edge stage=%d tried=%d new=%d", j, len(tried), len(new))
            run_configs(frame, j, new)
        else:  # the best tree configuration under every half-life
            best = ranking(j).filter(pl.col("kind") == "tree").row(0, named=True)
            base = config_from_dict(json.loads(best["config"]))
            variants = [TreeConfig(**(asdict(base) | {"half_life": h})) for h in HALF_LIVES]
            run_configs(frame, j, variants)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
