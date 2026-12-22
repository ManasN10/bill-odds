"""The model matrix: which rows each stage model learns from, their labels, weights and features.

See docs/MODEL_CARD.md §1.4-1.6 for the statistics; in short:

- **Rows of stage model j** (j = 1..4): every forecast row (bill, d) whose stage on d is below j
  and whose bill eventually reached M_{j-1}. **Label:** did the bill go on to reach M_j?
  `current_stage` is a feature, so one model serves bills at every earlier stage.
- **Weights (D-54):** every bill-day row weighs the same, times its session's recency weight
  0.5^((S - 1 - s) / h) for a fold predicting session S. No weight depends on the bill's
  future.
- **Features:** the `active` features of model/feature_registry.yaml, plus the optional
  committee congestion ratio computed here from two point-in-time features.

Two encodings, both fitted on a fold's training rows only:
- `LinearEncoder` for logistic regression: missing numbers get the training median plus a
  missing indicator, numbers are standardized, categories are one-hot (rare ones pooled), and
  three regime interactions are added (D-07, D-08);
- `TreeEncoder` for LightGBM: numbers stay as they are (NaN for missing), categories become
  integer codes that LightGBM splits on as categories.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import polars as pl
import yaml

from model.splits import CHECKPOINT_FLAGS, KEY_COLUMNS, LABEL_COLUMNS

REPO_ROOT = Path(__file__).resolve().parents[1]
REGISTRY = REPO_ROOT / "model" / "feature_registry.yaml"

STAGE_MODELS = (1, 2, 3, 4)
CONGESTION = "committee_congestion"
# Categories seen in fewer than this share of training rows are pooled as "other" for the
# linear model, so a committee with a handful of bills does not get its own coefficient.
MIN_CATEGORY_SHARE = 0.001
# Regime interactions for the linear model (D-07): whether the patron's alignment with the
# majority or the governor matters differently when one party holds everything.
INTERACTIONS = (
    ("patron_matches_governor_party", "unified_government"),
    ("patron_is_majority", "unified_government"),
    ("patron_matches_governor_party", "patron_is_majority"),
)


@dataclass(frozen=True)
class Feature:
    name: str
    kind: str  # "number", "bool" or "category"


# A row's outcome, identity and bookkeeping columns: never a model input (invariant 1).
NOT_FEATURES = (*LABEL_COLUMNS, *KEY_COLUMNS, *CHECKPOINT_FLAGS,
                "y", "fold", "p", "is_carryover", "cluster")  # fmt: skip


def active_features(path: Path = REGISTRY, congestion: bool = False) -> list[Feature]:
    """The registry's active features in registry order, with `current_stage` treated as a
    category (stages are not evenly spaced steps). With `congestion`, the ratio is added."""
    registry = yaml.safe_load(path.read_text())
    kinds = {"int": "number", "float": "number", "bool": "bool", "category": "category"}
    out = [
        Feature(f["name"], "category" if f["name"] == "current_stage" else kinds[f["type"]])
        for f in registry["features"]
        if f["status"] == "active"
    ]
    if congestion:
        derived = {f["name"]: f for f in registry["features"] if f["status"] == "derived"}
        if CONGESTION not in derived:  # fail loud: every model input is registered
            raise ValueError(f"{CONGESTION} is not registered as a derived feature")
        out.append(Feature(CONGESTION, "number"))
    leaked = {f.name for f in out} & set(NOT_FEATURES)
    if leaked:
        raise ValueError(f"label, key or bookkeeping columns cannot be features: {sorted(leaked)}")
    return out


def congestion_expr() -> pl.Expr:
    """Committee congestion: the committee's open bills per day left before the deadline that
    applies to the bill's chamber (crossover while it is still in its chamber of origin, stage
    below 2; the committee deadline after that), with days left floored at 1. Every input is a
    point-in-time feature of the same row; the registry lists them (`derived_from`) and a test
    checks this expression reads exactly those. NULL when the bill is not in a committee."""
    days_left = (
        pl.when(pl.col("current_stage") < 2)
        .then(pl.col("days_to_crossover"))
        .otherwise(pl.col("days_to_committee_deadline"))
    )
    ratio = pl.col("committee_backlog_as_of_d") / pl.max_horizontal(pl.lit(1), days_left)
    return ratio.cast(pl.Float64).alias(CONGESTION)


def add_congestion(frame: pl.DataFrame) -> pl.DataFrame:
    """The frame with `committee_congestion` added, for history and live alike."""
    return frame.with_columns(congestion_expr())


def stage_rows(frame: pl.DataFrame, j: int) -> pl.DataFrame:
    """Stage model j's rows and label `y` (1 if the bill went on to reach M_j)."""
    if j not in STAGE_MODELS:
        raise ValueError(f"no stage model {j}")
    covered = (pl.col("current_stage") < j) & (pl.col("final_stage") >= j - 1)
    return frame.filter(covered).with_columns((pl.col("final_stage") >= j).cast(pl.Int8).alias("y"))


def recency_weights(
    session_year: pl.Series, target_year: int, half_life: float | None
) -> np.ndarray:
    """0.5^((target - 1 - s) / h): the latest training session weighs 1, one `h` sessions
    earlier weighs 1/2. `None` (h = infinity) weighs every session the same. Depends only on
    the row's session, never on the bill's future (D-54)."""
    age = (target_year - 1 - session_year.to_numpy()).astype(float)
    if (age < 0).any():
        raise ValueError("a training row is not before the target session")
    if half_life is None:
        return np.ones(len(age))
    return np.power(0.5, age / half_life)


def row_weights(rows: pl.DataFrame, target_year: int, half_life: float | None) -> np.ndarray:
    """The weight of every training row, the one function every fit uses (D-54): equal per
    bill-day times the recency weight of the row's session. It reads only `session_year`, so
    no row's weight can depend on the bill's future or on how many rows the bill has."""
    return recency_weights(rows["session_year"], target_year, half_life)


def _as_float(frame: pl.DataFrame, name: str) -> np.ndarray:
    return frame[name].cast(pl.Float64).to_numpy().astype(float)  # NULL -> NaN


@dataclass
class LinearEncoder:
    """Fitted on training rows; turns any frame into a standardized design matrix."""

    features: list[Feature]
    interactions: tuple[tuple[str, str], ...] = INTERACTIONS
    medians: dict[str, float] = field(default_factory=dict)
    has_missing: dict[str, bool] = field(default_factory=dict)
    levels: dict[str, list[str]] = field(default_factory=dict)
    means: np.ndarray | None = None
    stds: np.ndarray | None = None
    columns: list[str] = field(default_factory=list)

    def fit(self, frame: pl.DataFrame) -> LinearEncoder:
        for f in self.features:
            if f.kind == "category":
                values = frame[f.name].cast(pl.Utf8).fill_null("missing")
                counts = values.value_counts().sort(["count", f.name], descending=[True, False])
                keep = counts.filter(pl.col("count") >= MIN_CATEGORY_SHARE * frame.height)
                self.levels[f.name] = sorted(keep[f.name].to_list())
            else:
                x = _as_float(frame, f.name)
                self.has_missing[f.name] = bool(np.isnan(x).any())
                self.medians[f.name] = float(np.nanmedian(x)) if (~np.isnan(x)).any() else 0.0
        raw, self.columns = self._raw(frame)
        self.means = raw.mean(axis=0)
        std = raw.std(axis=0)
        self.stds = np.where(std > 0, std, 1.0)
        return self

    def _raw(self, frame: pl.DataFrame) -> tuple[np.ndarray, list[str]]:
        cols: list[np.ndarray] = []
        names: list[str] = []
        for f in self.features:
            if f.kind == "category":
                values = frame[f.name].cast(pl.Utf8).fill_null("missing").to_numpy()
                known = set(self.levels[f.name])
                for level in self.levels[f.name]:
                    cols.append((values == level).astype(float))
                    names.append(f"{f.name}={level}")
                cols.append(np.array([v not in known for v in values], dtype=float))
                names.append(f"{f.name}=other")
            else:
                x = _as_float(frame, f.name)
                missing = np.isnan(x)
                cols.append(np.where(missing, self.medians[f.name], x))
                names.append(f.name)
                if self.has_missing[f.name]:
                    cols.append(missing.astype(float))
                    names.append(f"{f.name}__missing")
        for a, b in self.interactions:
            cols.append(np.nan_to_num(_as_float(frame, a)) * np.nan_to_num(_as_float(frame, b)))
            names.append(f"{a}*{b}")
        return np.column_stack(cols), names

    def transform(self, frame: pl.DataFrame) -> np.ndarray:
        raw, _ = self._raw(frame)
        return (raw - self.means) / self.stds


@dataclass
class TreeEncoder:
    """Numbers as they are (NaN for missing), categories as integer codes from the training
    rows (an unseen category becomes NaN, which LightGBM treats as missing)."""

    features: list[Feature]
    levels: dict[str, list[str]] = field(default_factory=dict)

    def fit(self, frame: pl.DataFrame) -> TreeEncoder:
        for f in self.features:
            if f.kind == "category":
                self.levels[f.name] = sorted(frame[f.name].cast(pl.Utf8).drop_nulls().unique())
        return self

    @property
    def columns(self) -> list[str]:
        return [f.name for f in self.features]

    @property
    def categorical(self) -> list[int]:
        return [i for i, f in enumerate(self.features) if f.kind == "category"]

    def transform(self, frame: pl.DataFrame) -> np.ndarray:
        cols = []
        for f in self.features:
            if f.kind == "category":
                code = {v: float(i) for i, v in enumerate(self.levels[f.name])}
                values = frame[f.name].cast(pl.Utf8).to_list()
                cols.append(np.array([code.get(v, np.nan) for v in values], dtype=float))
            else:
                cols.append(_as_float(frame, f.name))
        return np.column_stack(cols)
