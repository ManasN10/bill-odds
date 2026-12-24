"""The evaluation split (invariant 4, D-05, D-06, D-54): folds, the test-session guard, sources."""

import ast
from datetime import date
from pathlib import Path

import duckdb
import polars as pl
import pytest
import yaml

from model import splits as sp

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_each_fold_trains_only_on_earlier_sessions():
    for fold in sp.backtest_folds():
        assert fold.train_years == tuple(range(2016, fold.target_year))
        assert all(y < fold.target_year for y in fold.train_years)


def test_no_backtest_fold_reads_the_test_session():
    years = {y for f in sp.backtest_folds() for y in (*f.train_years, f.target_year)}
    assert years == set(range(2016, 2026))
    assert 2026 not in years


def test_folds_2019_to_2022_are_labelled_as_scored_on_legiscan():
    sources = {f.target_year: f.label_source for f in sp.backtest_folds()}
    assert sources == {2019: "LegiScan", 2020: "LegiScan", 2021: "LegiScan", 2022: "LegiScan",
                       2023: "LIS", 2024: "LIS", 2025: "LIS"}  # fmt: skip


def test_the_test_session_is_refused():
    splits = sp.load_splits()
    with pytest.raises(sp.TestSessionError):
        sp.assert_no_test_session([2024, 2025, 2026], splits)


def _write_splits(tmp_path, **changes):
    raw = yaml.safe_load(sp.SPLITS_YAML.read_text()) | changes
    path = tmp_path / "splits.yaml"
    path.write_text(yaml.safe_dump(raw))
    return path


def test_a_fold_on_or_after_the_test_session_is_a_config_error(tmp_path):
    with pytest.raises(ValueError, match="invariant 4"):
        sp.load_splits(_write_splits(tmp_path, backtest_folds=[2019, 2026]))


def test_the_one_time_test_fold_is_refused_once_logged(tmp_path):
    unlogged = sp.load_splits(_write_splits(tmp_path, test_run_logged=False))
    fold = sp.one_time_test_fold(unlogged)
    assert fold.target_year == 2026 and fold.train_years[-1] == 2025
    logged = sp.load_splits(_write_splits(tmp_path, test_run_logged=True))
    with pytest.raises(sp.TestSessionError, match="already run"):
        sp.one_time_test_fold(logged)


def test_the_committed_config_records_that_the_test_has_run():
    """The 2026 test ran once and is logged in D-06, so the committed config refuses it."""
    assert sp.load_splits().test_run_logged
    with pytest.raises(sp.TestSessionError, match="already run"):
        sp.one_time_test_fold()


def _names_used(path: Path) -> set[str]:
    """Every identifier, attribute and keyword name in a Python file."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.keyword) and node.arg:
            names.add(node.arg)
        elif isinstance(node, ast.alias):
            names.add(node.name.split(".")[-1])
    return names


def test_only_the_one_time_test_command_can_open_the_test_session():
    """D-06: the one path to the test session is `model.evaluate --run-test`. Any other module
    that names the opener (or the private flag that lets a frame include it) fails here."""
    openers = {"one_time_test_fold", "_allow_test"}
    allowed = {REPO_ROOT / "model" / "splits.py", REPO_ROOT / "model" / "evaluate.py"}
    code = [p for d in ("model", "ingest", "scripts") for p in (REPO_ROOT / d).rglob("*.py")]
    offenders = [str(p.relative_to(REPO_ROOT)) for p in code
                 if p not in allowed and _names_used(p) & openers]  # fmt: skip
    assert offenders == []


# A tiny warehouse with the four relations fold_frame reads. Each bill gets rows on the given
# dates, with the calendar features computed from a fixed day 1, crossover and scheduled end.
_CAL = {2021: ("2021-01-13", "2021-02-05", "2021-02-27"), 2023: ("2023-01-11", "2023-02-07",
        "2023-02-25"), 2025: ("2025-01-08", "2025-02-04", "2025-02-22")}  # fmt: skip


def _toy_warehouse(bills: list[tuple[str, int, str, list[str]]]) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("CREATE TABLE dim_session (session_code VARCHAR, session_year INT)")
    con.execute("CREATE TABLE dim_bill (bill_key VARCHAR, session_code VARCHAR, source VARCHAR)")
    con.execute("CREATE TABLE label_bill_outcome (bill_key VARCHAR, enacted INT, "
                "policy_enacted INT, terminal_class VARCHAR)")  # fmt: skip
    con.execute("CREATE TABLE label_stage_timeline (bill_key VARCHAR, milestone VARCHAR)")
    con.execute("CREATE TABLE feat_bill_day (bill_key VARCHAR, session_code VARCHAR, "
                "snapshot_date DATE, current_stage INT, session_day INT, days_to_crossover INT, "
                "days_to_adjournment INT)")  # fmt: skip
    for year in sorted({b[1] for b in bills}):
        con.execute("INSERT INTO dim_session VALUES (?, ?)", [f"{year}1", year])
    for key, year, source, days in bills:
        con.execute("INSERT INTO dim_bill VALUES (?, ?, ?)", [key, f"{year}1", source])
        con.execute("INSERT INTO label_bill_outcome VALUES (?, 0, 0, 'failed')", [key])
        day_1, crossover, end = (date.fromisoformat(x) for x in _CAL[year])
        for d in map(date.fromisoformat, days):
            con.execute(
                "INSERT INTO feat_bill_day VALUES (?, ?, ?, 0, ?, ?, ?)",
                [key, f"{year}1", d, (d - day_1).days + 1, (crossover - d).days, (end - d).days],
            )
    return con


_DAYS_2023 = ["2023-01-05", "2023-01-10", "2023-02-06", "2023-02-24"]
_DAYS_2025 = ["2025-01-02", "2025-01-07"]


def test_the_legiscan_copy_of_2023_never_reaches_a_frame():
    """D-28: the LegiScan copy of 2023-2024 served the overlap check only. Should it ever land
    in the database, fold_frame stops rather than train or score on it."""
    con = _toy_warehouse([("20231:HB1", 2023, "lis", _DAYS_2023),
                          ("20231:HB2", 2023, "legiscan", _DAYS_2023)])  # fmt: skip
    with pytest.raises(sp.SourceError, match="2023 must come from lis"):
        sp.fold_frame(con, [2023], ["current_stage"])
    clean = _toy_warehouse([("20231:HB1", 2023, "lis", _DAYS_2023)])
    assert sp.fold_frame(clean, [2023], ["current_stage"]).height == 4


def test_a_legiscan_2023_copy_blocks_later_frames_too():
    """2025's prior-rate features read 2023-2024 labels, so a LegiScan 2023 bill anywhere in the
    database stops a frame of 2025 alone."""
    con = _toy_warehouse([("20231:HB2", 2023, "legiscan", _DAYS_2023),
                          ("20251:HB1", 2025, "lis", _DAYS_2025)])  # fmt: skip
    with pytest.raises(sp.SourceError, match="2023"):
        sp.fold_frame(con, [2025], ["current_stage"])


def test_checkpoint_flags_follow_the_calendar_features():
    """at_filing is a bill's first row; launch is day 0; the eves are one day before crossover
    and before the scheduled end as known that day."""
    con = _toy_warehouse([("20231:HB1", 2023, "lis", _DAYS_2023),
                          ("20231:HB2", 2023, "lis", ["2023-02-06", "2023-02-24"])])  # fmt: skip
    frame = sp.fold_frame(con, [2023], ["current_stage"])
    flagged = {
        (row["bill_key"], flag): row["snapshot_date"]
        for row in frame.iter_rows(named=True)
        for flag in sp.CHECKPOINT_FLAGS
        if row[flag]
    }
    assert flagged == {
        ("20231:HB1", "is_at_filing"): date(2023, 1, 5),
        ("20231:HB1", "is_launch"): date(2023, 1, 10),
        ("20231:HB1", "is_crossover_eve"): date(2023, 2, 6),
        ("20231:HB1", "is_adjournment_eve"): date(2023, 2, 24),
        ("20231:HB2", "is_at_filing"): date(2023, 2, 6),
        ("20231:HB2", "is_crossover_eve"): date(2023, 2, 6),
        ("20231:HB2", "is_adjournment_eve"): date(2023, 2, 24),
    }


def test_a_checkpoint_on_two_dates_in_one_session_is_refused():
    con = _toy_warehouse([("20231:HB1", 2023, "lis", _DAYS_2023)])
    con.execute(
        "UPDATE feat_bill_day SET days_to_adjournment = 1 WHERE snapshot_date = '2023-02-06'"
    )
    with pytest.raises(ValueError, match="more than one date"):
        sp.fold_frame(con, [2023], ["current_stage"])


def test_adjournment_eves_use_the_scheduled_end_known_that_day(warehouse):
    """2020 was scheduled to end Mar 7 and ran to Mar 12: the eve is Mar 6. 2021's end was
    revised on Feb 4 from Feb 11 to Feb 27 (the realized end was Mar 1): the eve is Feb 26."""
    frame = sp.fold_frame(warehouse, [2020, 2021], [])
    eves = (
        frame.filter(pl.col("is_adjournment_eve"))
        .group_by("session_year")
        .agg(pl.col("snapshot_date").unique())
    )
    assert dict(eves.iter_rows()) == {2020: [date(2020, 3, 6)], 2021: [date(2021, 2, 26)]}


def test_frames_refuse_the_test_and_live_sessions_and_unknown_columns():
    con = _toy_warehouse([("20231:HB1", 2023, "lis", _DAYS_2023)])
    with pytest.raises(sp.TestSessionError):
        sp.fold_frame(con, [2023, 2026], ["current_stage"])
    with pytest.raises(ValueError, match="live"):
        sp.fold_frame(con, [2027], ["current_stage"])
    with pytest.raises(ValueError, match="not columns"):
        sp.fold_frame(con, [2023], ["enacted"])


def test_every_backtest_frame_has_labels_and_no_source_mismatch(warehouse):
    """On the real warehouse: 2016-2022 are LegiScan, 2023-2025 LIS (fold_frame raises
    otherwise), and every forecast row has a label."""
    frame = sp.fold_frame(warehouse, list(range(2016, 2026)), ["current_stage"])
    assert set(frame["session_year"]) == set(range(2016, 2026))
    assert frame["enacted"].null_count() == 0


def test_the_production_fold_needs_the_logged_test_and_ends_at_2026():
    """The freeze may learn from 2026 only once its one-time test is logged (invariant 4)."""
    import dataclasses

    from model.splits import TestSessionError, load_splits, production_fold

    splits = load_splits()
    fold = production_fold(splits)
    assert fold.target_year == splits.live_session
    assert fold.train_years == tuple(range(splits.first_training_session, 2027))
    with pytest.raises(TestSessionError, match="not logged"):
        production_fold(dataclasses.replace(splits, test_run_logged=False))
