"""The 2027 grade's outcome path on real closed sessions (D-66): `grading.official_outcomes`,
the function the live grade will call, run on the real warehouse for every backtest fold from
2019 to 2025. 2026 is the one-time test session and is never read here (invariant 4).

Three checks, from the bill up:
1. Bill by bill, its outcome, secondary target, terminal class, carryover flag, cluster and
   final stage equal the labels the committed backtest was scored on.
2. For the LIS sessions (2023-2025), "enacted" agrees with an independent raw source: a
   chapter number in the newest Bills.csv (`Chapter_id`), a label-only field (invariant 1).
3. The whole final grade, with outcomes from this path instead of the backtest's own frame,
   gives back every number of each fold's committed `reports/backtest/<year>/metrics.json`.

The test grading code (tests/test_grading.py) proves the scoring on 2025 with outcomes taken
from the backtest frame; this file proves the outcome path itself, on seven sessions.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import duckdb
import polars as pl
import pytest

from model import grading as gr

ROOT = Path(__file__).resolve().parents[1]
WAREHOUSE = ROOT / "data" / "warehouse" / "bill_odds.duckdb"
BRONZE_BILLS = ROOT / "data" / "warehouse" / "bronze" / "bills"
PREDICTIONS = ROOT / "data" / "_local" / "backtest" / "predictions.parquet"
FOLDS = list(range(2019, 2026))  # never 2026: the one-time test session
LABELS = ["enacted", "policy_enacted", "terminal_class", "is_carryover", "cluster"]

pytestmark = pytest.mark.skipif(
    not (PREDICTIONS.exists() and WAREHOUSE.exists()),
    reason="needs the local backtest predictions and warehouse",
)


def end_of_record(year: int) -> dt.date:
    """A day after every outcome of the session is recorded (the reconvened session and the
    governor's last deadline are in April and May)."""
    return dt.date(year, 12, 31)


@pytest.fixture(scope="module")
def con():
    c = duckdb.connect(str(WAREHOUSE), read_only=True)
    yield c
    c.close()


@pytest.fixture(scope="module")
def predictions() -> pl.DataFrame:
    return pl.read_parquet(PREDICTIONS).filter(pl.col("fold").is_in(FOLDS))


def official(con, year: int) -> pl.DataFrame:
    return gr.official_outcomes(con, f"{year}1", end_of_record(year), BRONZE_BILLS, {})


@pytest.mark.parametrize("year", FOLDS)
def test_official_outcomes_equal_the_backtest_labels_bill_by_bill(con, predictions, year):
    want = (
        predictions.filter(pl.col("fold") == year)
        .unique("bill_key")
        .select("bill_key", *LABELS, pl.col("final_stage").cast(pl.Int64).alias("stage"))
    )
    got = official(con, year).select(
        "bill_key", *LABELS, pl.col("stage_reached").cast(pl.Int64).alias("stage")
    )
    assert got["bill_key"].is_unique().all()
    joined = want.join(got, on="bill_key", how="left", suffix="_got")
    assert joined.filter(pl.col("enacted_got").is_null()).height == 0, "a graded bill is missing"
    for col in [*LABELS, "stage"]:
        diff = joined.filter(pl.col(col).ne_missing(pl.col(f"{col}_got")))
        assert diff.height == 0, (year, col, diff.head(5).to_dicts())
    # A closed session has no open bill, so no outcome is left null.
    assert official(con, year).filter(pl.col("terminal_class") == "open").height == 0


@pytest.mark.parametrize("year", [2023, 2024, 2025])
def test_enacted_agrees_with_the_chapter_number_in_the_raw_bills_file(con, year):
    parts = BRONZE_BILLS / f"session_code={year}1"
    chapter = dict(
        duckdb.sql(
            f"""SELECT trim(bill_id), nullif(trim(chapter_id), '') IS NOT NULL
                FROM read_parquet('{parts}/*.parquet')
                QUALIFY fetched_at_utc = max(fetched_at_utc) OVER ()"""
        ).fetchall()
    )
    got = official(con, year)
    mismatch = [
        (k, e, chapter.get(k.split(":", 1)[1]))
        for k, e in got.select("bill_key", "enacted").iter_rows()
        if chapter.get(k.split(":", 1)[1]) != bool(e)
    ]
    assert mismatch == [], mismatch[:5]


def test_the_stage_reached_never_runs_ahead_of_the_day_it_is_counted_through(con):
    """The interim grade counts stages through a day; a later day can only add stages."""
    early = gr.official_outcomes(con, "20251", dt.date(2025, 2, 5), BRONZE_BILLS, {})
    late = official(con, 2025)
    both = early.join(late, on="bill_key", suffix="_late")
    assert both.height == late.height
    assert both.filter(pl.col("stage_reached") > pl.col("stage_reached_late")).height == 0
    assert both.filter(pl.col("stage_reached") < pl.col("stage_reached_late")).height > 0


def test_the_committee_flag_reads_the_bills_version_a_first_forecast_used(con):
    """D-61's breakdown on a real file: each bill's flag comes from the version its first
    forecast's manifest names; a version no bill used leaves the flag unknown."""
    parts = BRONZE_BILLS / "session_code=20251"
    sha, n_with = duckdb.sql(
        f"""SELECT any_value(source_sha256),
                   count(*) FILTER (WHERE nullif(trim(last_house_committee_id), '') IS NOT NULL
                                       OR nullif(trim(last_senate_committee_id), '') IS NOT NULL)
            FROM read_parquet('{parts}/*.parquet')"""
    ).fetchall()[0]
    keys = official(con, 2025)["bill_key"].to_list()
    got = gr.official_outcomes(
        con, "20251", end_of_record(2025), BRONZE_BILLS, dict.fromkeys(keys, sha)
    )
    flags = got["has_committee_at_first"]
    assert flags.null_count() == 0 and int(flags.sum()) <= n_with
    unknown = gr.official_outcomes(
        con, "20251", end_of_record(2025), BRONZE_BILLS, {keys[0]: "0" * 64}
    )
    assert unknown["has_committee_at_first"].null_count() == unknown.height


def snapshots(d: pl.DataFrame, version: str) -> pl.DataFrame:
    """The fold's forecasts as the snapshots the pipeline would have published (as in
    tests/test_grading.py)."""
    stage = pl.col("current_stage")
    return d.unique(["bill_key", "snapshot_date"], keep="first", maintain_order=True).select(
        "bill_key",
        pl.lit(version).alias("model_version"),
        pl.col("snapshot_date").alias("as_of"),
        (pl.col("snapshot_date").cast(pl.String) + "T23:00:00Z").alias("generated_at_utc"),
        pl.lit("open").alias("status"),
        stage.cast(pl.Int32),
        pl.col("p_staged").alias("p_law"),
        *[pl.when(stage < j).then(pl.col(f"s{j}")).alias(f"p{j}") for j in range(1, 5)],
    )


@pytest.mark.slow
@pytest.mark.parametrize("year", FOLDS)
def test_graded_with_official_outcomes_each_fold_gives_back_its_committed_report(
    con, predictions, year
):
    d = predictions.filter(pl.col("fold") == year)
    version = f"backtest-{year}"
    orders = {c: d.filter(pl.col("checkpoint") == c)["bill_key"].to_list() for c in gr.CHECKPOINTS}
    days = {
        c: d.filter(pl.col("checkpoint") == c)["snapshot_date"].unique().item()
        for c in ("launch", "crossover_eve", "adjournment_eve")
    }
    outcomes = official(con, year).with_columns(
        pl.lit(None, pl.Boolean).alias("has_committee_at_first")
    )
    base = d.select(
        "bill_key", "checkpoint", "p_B1", "p_B2", "p_B3", *gr.PARTY_GROUPS,
        pl.lit(version).alias("model_version"),
    )  # fmt: skip
    got = gr.final(snapshots(d, version), outcomes, base, days, year=year, orders=orders)
    want = json.loads((ROOT / "reports" / "backtest" / str(year) / "metrics.json").read_text())
    v = got["versions"][version]
    assert not got["preliminary"]
    for c, w in want["checkpoints"].items():
        g = json.loads(json.dumps(v["checkpoints"][c]))
        for k in ("n_bills", "n_rows", "n_clusters", "base_rate"):
            assert g[k] == w[k], (year, c, k)
        for m in gr.GRADED:
            assert g["models"][m] == w["models"][m], (year, c, m)
