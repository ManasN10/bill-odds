"""Which sessions a model may learn from and be scored on (invariant 4, D-05, D-06, D-10, D-54).

The evaluation design lives in config/splits.yaml; this module turns it into folds and is the
one gate between the models and the warehouse rows.

**Rolling-origin folds.** For each fold year S in `backtest_folds` (2019-2025), a model is fit
on every session from `first_training_session` (2016) up to S - 1 and scored on S. Splitting
by session, never at random, is the honest choice for a forecast: within a session, bills share
a calendar, a governor and a mood, so a random split would let the model peek at the session
it is predicting.

**The one-time test session (2026).** No fold, tuning step or baseline may read it.
`fold_frame` refuses any request that includes it; `one_time_test_fold` is the only way to get
it, refuses once `test_run_logged` is true, and is called only by the one-time test command
(`model/evaluate.py --run-test`, which also writes the log entry; tests/test_splits.py checks
that no other module calls it).

**Two sources.** Sessions before `lis_first_session` (2016-2022) come from LegiScan, the rest
from LIS. The warehouse holds only the LIS copy of 2023-2024; the LegiScan copy exists in the
overlap-check database alone (D-28). `fold_frame` checks every bill's source against its year,
for every session up to the latest one requested (the prior-rate features read earlier
sessions), so the LegiScan copy can never reach a training or scoring frame. Folds 2019-2022
are scored on LegiScan-sourced labels; `Fold.label_source` says so, and every fold result must
show it.

**Checkpoints (D-10, D-54).** A fold is scored at four points in each bill's life, counting only
bills still open then (a bill has forecast rows only while open, D-46):
- `at_filing`: the bill's first forecast row;
- `launch`: day 0, the day before the session opens;
- `crossover_eve`: the forecast published on the morning of crossover day, so its data run
  through the day before;
- `adjournment_eve`: the morning of the last scheduled day, data through the day before. The
  scheduled end is the one known on the day (`days_to_adjournment`, sql/macros/calendar.sql):
  2021's was revised on Feb 4 to Feb 27, so its eve is Feb 26. The realized end is never used
  (D-43).

**Preprocessing.** Anything fitted (rates, scalers, encoders) is fitted on a fold's training
frame only and then applied to its scoring frame.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb
import polars as pl
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SPLITS_YAML = REPO_ROOT / "config" / "splits.yaml"

CHECKPOINTS = ("at_filing", "launch", "crossover_eve", "adjournment_eve")


class TestSessionError(RuntimeError):
    """Raised when anything other than the one-time test asks for the test session."""


class SourceError(RuntimeError):
    """Raised when a session's bills do not come from the source its year requires."""


@dataclass(frozen=True)
class Splits:
    first_training_session: int
    lis_first_session: int
    backtest_folds: tuple[int, ...]
    test_session: int
    test_run_logged: bool
    live_session: int
    checkpoints: tuple[str, ...]

    def source_for(self, year: int) -> str:
        """The warehouse source a session's bills must come from (dim_bill.source)."""
        return "lis" if year >= self.lis_first_session else "legiscan"


@dataclass(frozen=True)
class Fold:
    """Fit on `train_years`, score on `target_year`."""

    target_year: int
    train_years: tuple[int, ...]
    label_source: str  # "LegiScan" or "LIS": where the scored labels come from

    @property
    def name(self) -> str:
        return str(self.target_year)


def load_splits(path: Path = SPLITS_YAML) -> Splits:
    """Read and check config/splits.yaml. The checks make a bad edit fail loudly."""
    raw = yaml.safe_load(path.read_text())
    splits = Splits(
        first_training_session=int(raw["first_training_session"]),
        lis_first_session=int(raw["lis_first_session"]),
        backtest_folds=tuple(int(y) for y in raw["backtest_folds"]),
        test_session=int(raw["test_session"]),
        test_run_logged=bool(raw["test_run_logged"]),
        live_session=int(raw["live_session"]),
        checkpoints=tuple(raw["checkpoints"]),
    )
    folds = splits.backtest_folds
    if list(folds) != sorted(set(folds)):
        raise ValueError(f"backtest_folds must be sorted and unique: {folds}")
    if folds[0] <= splits.first_training_session:
        raise ValueError("the first fold needs at least one earlier training session")
    if max(folds) >= splits.test_session:
        raise ValueError("every backtest fold must come before the test session (invariant 4)")
    if not splits.test_session < splits.live_session:
        raise ValueError("the test session must come before the live session")
    if set(splits.checkpoints) != set(CHECKPOINTS):
        raise ValueError(f"checkpoints must be {CHECKPOINTS}, got {splits.checkpoints}")
    return splits


def assert_no_test_session(years: list[int] | tuple[int, ...], splits: Splits) -> None:
    """Refuse any list of sessions that includes the one-time test session (invariant 4)."""
    if splits.test_session in years:
        raise TestSessionError(
            f"session {splits.test_session} is the one-time test session: only "
            "`model.evaluate --run-test` may read it (D-06)"
        )


def _fold(target: int, splits: Splits) -> Fold:
    train = tuple(range(splits.first_training_session, target))
    source = splits.source_for(target)
    return Fold(target, train, "LIS" if source == "lis" else "LegiScan")


def backtest_folds(splits: Splits | None = None) -> list[Fold]:
    """The rolling-origin folds, each checked to stay clear of the test session."""
    splits = splits or load_splits()
    folds = [_fold(target, splits) for target in splits.backtest_folds]
    for fold in folds:
        assert_no_test_session((*fold.train_years, fold.target_year), splits)
    return folds


def one_time_test_fold(splits: Splits | None = None) -> Fold:
    """The 2026 test fold. Only the one-time test command may call this (D-06): it trains on
    every session before the test session and scores the test session, once."""
    splits = splits or load_splits()
    if splits.test_run_logged:
        raise TestSessionError("the one-time test has already run and is logged (D-06)")
    return _fold(splits.test_session, splits)


def production_fold(splits: Splits | None = None, train_through: int | None = None) -> Fold:
    """The production model's fold (Phase 7 freeze, D-18): fit on every session through
    `production_train_through` (2026), score the live session. Allowed only once the one-time
    test has run and is logged: before that, no model may learn from 2026 (invariant 4)."""
    splits = splits or load_splits()
    if not splits.test_run_logged:
        raise TestSessionError("the one-time test is not logged yet: no model may fit on "
                               f"{splits.test_session} (D-06)")  # fmt: skip
    if train_through is None:
        train_through = int(yaml.safe_load(SPLITS_YAML.read_text())["production_train_through"])
    return Fold(splits.live_session, tuple(range(splits.first_training_session,
                                                  train_through + 1)), "LIS")  # fmt: skip


def production_frame(
    con: duckdb.DuckDBPyConnection, columns: list[str], splits: Splits | None = None
) -> pl.DataFrame:
    """Forecast rows of the production fold's training sessions, test session included (its
    test is logged; `production_fold` refuses otherwise). The only reader of the test session
    besides the one-time test itself."""
    splits = splits or load_splits()
    fold = production_fold(splits)
    return fold_frame(con, list(fold.train_years), columns, splits, _allow_test=True)


# Columns of a frame that are not features: keys, checkpoint flags and labels. A model's fit
# columns must never include them (the labels are the outcome itself).
KEY_COLUMNS = ("bill_key", "session_year", "snapshot_date")
CHECKPOINT_FLAGS = tuple(f"is_{c}" for c in CHECKPOINTS)
LABEL_COLUMNS = ("enacted", "policy_enacted", "terminal_class", "final_stage")

# The rows of a frame: every open bill-day of the requested sessions, its checkpoint flags and its
# labels. Column names are checked against feat_bill_day before they reach the SQL. The flags
# come from the registered calendar features, so the scheduled end as known on the day (2021's
# Feb 4 revision included, sql/macros/calendar.sql) is defined in one place only.
# The feature columns of a forecast row, shared by the training reader (`fold_frame`) and the
# live reader (`live_frame`), so a live row is the same SELECT of the same table as a training
# row (training/serving parity, invariant 1). Only the training reader adds labels.
_ROW_COLUMNS = "f.bill_key, s.session_year, f.snapshot_date, {columns}"

_FRAME_SQL = (
    """
SELECT """
    + _ROW_COLUMNS
    + """,
       f.snapshot_date = min(f.snapshot_date) OVER (PARTITION BY f.bill_key) AS is_at_filing,
       f.session_day = 0                                                   AS is_launch,
       f.days_to_crossover = 1                                             AS is_crossover_eve,
       f.days_to_adjournment = 1                                           AS is_adjournment_eve,
       o.enacted, o.policy_enacted, o.terminal_class,
       coalesce(m.final_stage, 0)                                          AS final_stage
FROM feat_bill_day AS f
JOIN dim_session AS s USING (session_code)
JOIN label_bill_outcome AS o USING (bill_key)
LEFT JOIN (
    -- the highest milestone the bill ever reached (a label: the stage models' targets)
    SELECT bill_key, max(CAST(substr(milestone, 2) AS INTEGER)) AS final_stage
    FROM label_stage_timeline GROUP BY bill_key
) AS m USING (bill_key)
WHERE list_contains(?, s.session_year)
ORDER BY s.session_year, f.bill_key, f.snapshot_date
"""
)


def fold_frame(
    con: duckdb.DuckDBPyConnection,
    years: list[int] | tuple[int, ...],
    columns: list[str],
    splits: Splits | None = None,
    *,
    _allow_test: bool = False,
) -> pl.DataFrame:
    """Forecast rows of `years` with the requested feature `columns`, checkpoint flags
    (`is_at_filing`, `is_launch`, `is_crossover_eve`, `is_adjournment_eve`) and labels.

    Refuses the test session (unless the one-time test passes the private flag) and the live
    session, and checks the sources (see the module docstring). KEY_COLUMNS, CHECKPOINT_FLAGS
    and LABEL_COLUMNS are never features.
    """
    splits = splits or load_splits()
    years = sorted(set(years))
    if not _allow_test:
        assert_no_test_session(years, splits)
    if splits.live_session in years:
        raise ValueError(f"session {splits.live_session} is live: it has no labels to fit or score")
    select = _select_columns(con, columns)
    _check_sources(con, max(years), splits)
    frame = con.sql(_FRAME_SQL.format(columns=select), params=[years]).pl()
    if frame["enacted"].null_count():
        raise ValueError("a closed session has a forecast row with no enacted label")
    # The stage feature and the stage label are built separately; a row past its bill's final
    # stage would be dropped or mislabelled by the stage models without this check.
    if "current_stage" in frame.columns and (frame["current_stage"] > frame["final_stage"]).any():
        raise ValueError("a row's current stage is past the bill's final stage")
    _check_one_date_per_checkpoint(frame)
    return frame


def _select_columns(con: duckdb.DuckDBPyConnection, columns: list[str]) -> str:
    known = {r[0] for r in con.execute("DESCRIBE feat_bill_day").fetchall()}
    unknown = [c for c in columns if c not in known]
    if unknown:
        raise ValueError(f"not columns of feat_bill_day: {unknown}")
    return ", ".join(f"f.{c}" for c in columns) if columns else "NULL AS _none"


_LIVE_SQL = (
    """
SELECT """
    + _ROW_COLUMNS
    + """
FROM feat_bill_day AS f
JOIN dim_session AS s USING (session_code)
WHERE s.session_year = ? AND f.snapshot_date <= ?
ORDER BY f.bill_key, f.snapshot_date
"""
)


def live_frame(
    con: duckdb.DuckDBPyConnection,
    year: int,
    as_of: date,
    columns: list[str],
    splits: Splits | None = None,
) -> pl.DataFrame:
    """Every forecast row of session `year` dated on or before `as_of`, with the requested
    feature `columns` and no labels: what live scoring reads (D-50).

    The SELECT is the training reader's (`_ROW_COLUMNS`), from the same table, so a live row
    has exactly the columns and values a training row of that day has. `con` is the as-of build
    of the live session; the parity test reads a past session's replay build the same way.
    Refuses the one-time test session, like every reader but the test's own.
    """
    splits = splits or load_splits()
    assert_no_test_session([year], splits)
    select = _select_columns(con, columns)
    _check_sources(con, year, splits)  # the prior-rate features read earlier sessions' labels
    return con.sql(_LIVE_SQL.format(columns=select), params=[year, as_of]).pl()


def _check_sources(con: duckdb.DuckDBPyConnection, through: int, splits: Splits) -> None:
    """Every bill of every session up to `through` must come from its year's source. Not only
    the frame's own sessions: the prior-rate features of a session read earlier sessions' labels
    (D-46), so a LegiScan copy of 2023 in the database would reach 2025's rows through them."""
    rows = con.execute(
        """SELECT s.session_year, list(DISTINCT b.source ORDER BY b.source)
           FROM dim_bill AS b JOIN dim_session AS s USING (session_code)
           WHERE s.session_year <= ? GROUP BY ALL ORDER BY 1""",
        [through],
    ).fetchall()
    for year, sources in rows:
        expected = splits.source_for(year)
        if set(sources) != {expected}:
            raise SourceError(f"session {year} must come from {expected} only, found {sources}")


def _check_one_date_per_checkpoint(frame: pl.DataFrame) -> None:
    """launch and the two eves are calendar days, one per session. Two flagged dates would mean
    the calendar changed between them (a revision announced after the old eve), which needs a
    decision on which eve counts (D-54)."""
    for flag in ("is_launch", "is_crossover_eve", "is_adjournment_eve"):
        dates = (
            frame.filter(pl.col(flag))
            .group_by("session_year")
            .agg(pl.col("snapshot_date").n_unique().alias("n"))
        )
        if dates.filter(pl.col("n") > 1).height:
            raise ValueError(f"{flag} falls on more than one date in a session: {dates.rows()}")
