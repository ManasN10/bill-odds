"""Baseline forecasts: the simple models every real model must beat.

Baseline 2 (built now, for the walking skeleton; finished in Phase 3) is the empirical rate

    P(enacted | current_stage, is_short_session)

learned from the training sessions only: 2016-2025 (D-05). 2026 is the one-time test session
(invariant 4), so it never contributes to a rate.

**What is counted.** Each training bill counts once in every stage cell it reached while it had
forecast rows (`feat_bill_day`, which stops the day before resolution). So "stage 1 in a short
session" means: of the bills that were ever open at stage 1 in an odd-year session, the share
that became law. Counting bills rather than bill-days keeps a bill that sat in committee for 60
days from weighing 60 times as much as one decided in a week; the public scorecard scores each
open bill once per checkpoint, which is the same unit.

**Smoothing.** Additive (Laplace) smoothing with alpha = 1 adds one imaginary enacted and one
imaginary failed bill to each cell: p = (k + 1) / (n + 2). With n in the thousands this changes
nothing; it only keeps a small cell from claiming exactly 0% or 100%, which a probability
forecast must never do for an open bill.

**Why this baseline.** Stage is the strongest single signal (a bill that passed both chambers
is nearly always signed), and short odd-year sessions pass a different share of bills than
60-day even-year ones. A model that cannot beat this table is not worth its complexity.
"""

from __future__ import annotations

import argparse
import csv
import logging
from dataclasses import dataclass
from pathlib import Path

import duckdb
import yaml

from ingest.build_warehouse import DB_PATH

REPO_ROOT = Path(__file__).resolve().parents[1]
PRIORS_DIR = REPO_ROOT / "model" / "priors"
BASELINE2_CSV = PRIORS_DIR / "baseline2.csv"
SPLITS_YAML = REPO_ROOT / "config" / "splits.yaml"

# Additive smoothing: one imaginary success and one imaginary failure per cell (see docstring).
SMOOTHING_ALPHA = 1.0
# current_stage is the highest milestone reached by d (model/feature_registry.yaml):
# 0 none yet, 1 cleared a committee (M1), 2 passed a chamber (M2), 3 enrolled (M3).
# 4 (enacted) never appears: the spine stops before resolution.
STAGES = (0, 1, 2, 3)

log = logging.getLogger("model.baselines")


@dataclass(frozen=True)
class Rate:
    """One cell of Baseline 2."""

    is_short_session: bool
    current_stage: int
    n_bills: int
    n_enacted: int
    p_enacted: float


def training_years(splits_path: Path = SPLITS_YAML) -> list[int]:
    """Session years a model may learn from: first_training_session up to, not including, the
    one-time test session (invariant 4)."""
    splits = yaml.safe_load(splits_path.read_text())
    return list(range(int(splits["first_training_session"]), int(splits["test_session"])))


def smoothed(k: int, n: int, alpha: float = SMOOTHING_ALPHA) -> float:
    """Additive smoothing: (k + alpha) / (n + 2 alpha)."""
    return (k + alpha) / (n + 2 * alpha)


def fit_baseline2(con: duckdb.DuckDBPyConnection, years: list[int]) -> list[Rate]:
    """Count, per (is_short_session, current_stage), the training bills that reached that cell
    and how many were enacted. Every one of the 8 cells must have data."""
    rows = con.execute(
        """
        WITH bill_cell AS (
            SELECT DISTINCT f.bill_key, f.is_short_session, f.current_stage
            FROM feat_bill_day AS f
            JOIN dim_session AS s USING (session_code)
            WHERE list_contains(?, s.session_year)
        )
        SELECT c.is_short_session, c.current_stage, count(*) AS n, sum(o.enacted) AS k
        FROM bill_cell AS c
        JOIN label_bill_outcome AS o USING (bill_key)
        GROUP BY ALL
        ORDER BY c.is_short_session, c.current_stage
        """,
        [years],
    ).fetchall()
    rates = [
        Rate(bool(short), int(stage), int(n), int(k), smoothed(int(k), int(n)))
        for short, stage, n, k in rows
    ]
    cells = {(r.is_short_session, r.current_stage) for r in rates}
    missing = {(s, g) for s in (False, True) for g in STAGES} - cells
    if missing:
        raise ValueError(f"Baseline 2 has no training bills for cells {sorted(missing)}")
    return rates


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
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not args.fit:
        parser.error("nothing to do; pass --fit")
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
