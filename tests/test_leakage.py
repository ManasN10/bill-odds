"""Proofs that no feature uses the future (invariant 1, D-29, D-46, D-47, D-48).

Three kinds of evidence, from cheapest to most expensive:

1. **Source parity (D-29).** For 2023-2024 every active feature is computed twice, from LIS (the
   training warehouse) and from LegiScan (the overlap build of `ingest/overlap_check.py`), and
   must agree on at least 99% of (bill, day) rows. If the two sources disagreed, the model could
   learn which source a row came from instead of anything about the bill.

2. **Spine boundaries.** No forecast row on or after the bill's resolution date: with
   end-of-day features, the resolution day already contains the deciding event.

3. **Truncation invariance, by as-of replay (slow).** For each replay day d, the warehouse is
   rebuilt as it stood at the end of d (dbt var `asof_date`: every action dated after d is
   dropped, later sessions do not exist yet, and d's session becomes the "live" session). Every
   feature row on d must be identical to the full build's row. A feature that peeked past d
   would change when the future is removed. It is also the live code path: a day is forecast
   only once History covers it, and the live build then runs with asof_date set to that day
   (D-50), so a replayed day is computed exactly as live will compute it. On
   day 0 of a session it checks the prior-session aggregates against a warehouse that holds only
   earlier sessions (plus the new session's prefiled bills). Each replay also holds every
   earlier session in full, and all of those rows must equal the full build's too: a feature
   of 2018 must not change when 2019 and later are removed.

   **Blind spot.** The replay truncates the event log and the session list. Some inputs are
   not truncated, because they have no dated history: the newest Bills.csv (introduction date,
   scope by title), the final LegiScan bills and sponsors (chief patron), member party per
   session, the calendar and the reviewed seeds. Post-d information flowing through those
   would pass this test; they are covered instead by the as-of classes of each model's header,
   the forbidden-column list and the leakage review (D-48).

   **Canary.** A test that always passes proves nothing, so each replay and a copy of the full
   build carry one deliberately leaky column, `days_until_resolution` (dbt var
   `inject_canary`). The canary test asserts the comparison flags it.

The replays take about a minute each (`uv run pytest -q -m slow tests/test_leakage.py`). They
are built under `data/warehouse/_test/` and deleted after use; none touches the training
warehouse (`build_variant` refuses its path).
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import duckdb
import pytest

from ingest.build_warehouse import DB_PATH, WAREHOUSE_DIR, build_variant, run_dbt
from ingest.overlap_check import (
    MIN_FEATURE_PARITY,
    OVERLAP_DB,
    active_features,
    differs,
    feature_parity,
    spine_row_parity,
)
from ingest.overlap_check import connect as connect_overlap

TEST_DIR = WAREHOUSE_DIR / "_test"
CANARY = ("days_until_resolution", "int")  # reads the label: caught on day d
# reads every later session: caught in the earlier-session rows, which CANARY cannot reach
# (closed sessions have the same resolution dates in every build). Reading only the next session
# would not do: an earlier session's next session is at most d's, which the replay holds.
CANARY_NEXT = ("patron_bills_later_sessions", "int")

# Replay days: both sources, every phase of the calendar, and day 0 of a session in each source
# (the prior-aggregate check). Dates come from config/session_calendar.yaml (dim_session).
REPLAY_DAYS = {
    "2018-12-20": "LegiScan, 2019 prefile period (weekly rows, filing days)",
    "2019-01-08": "LegiScan, day 0 of 2019: priors from 2017-2018 only",
    "2020-02-11": "LegiScan, 2020 crossover day",
    "2021-02-20": "LegiScan, 2021 Special Session I, after the scheduled adjournment",
    "2022-03-25": "LegiScan, 2022 governor phase",
    "2023-01-10": "LIS legacy, day 0 of 2023: priors from 2021-2022 (LegiScan) only",
    "2024-03-04": "LIS legacy, 2024 committee deadline",
    "2025-02-04": "LIS blob, 2025 crossover day",
    "2025-04-02": "LIS blob, 2025 reconvened session",
    "2026-12-15": "LIS blob, live 2027 prefile period (weekly row); every 2016-2026 row compared",
}
DAY_ZERO = ("2019-01-08", "2023-01-10")
PRIOR_FEATURES = ("patron_prior_pass_rate", "committee_prior_kill_rate",
                  "committee_prior_no_vote_death_rate")  # fmt: skip


# ---------------------------------------------------------------------------- source parity


@pytest.fixture(scope="module")
def overlap():
    if not DB_PATH.exists() or not OVERLAP_DB.exists():
        pytest.skip("no overlap build: run `uv run python -m ingest.overlap_check` first")
    con = connect_overlap()
    yield con
    con.close()


def test_every_feature_agrees_across_sources_2023_2024(overlap):
    """D-29: each active feature from LegiScan agrees with LIS on >= 99% of (bill, day) rows."""
    parity = feature_parity(overlap)
    assert {p.feature for p in parity} == {name for name, _ in active_features()}
    failing = [
        f"{p.session_code} {p.feature}: {p.agreement:.4%} ({p.n_diff} rows; e.g. {p.examples[:2]})"
        for p in parity
        if not p.passed
    ]
    assert failing == []
    assert min(p.n_rows for p in parity) > 50_000  # both sessions really were compared


def test_both_sources_give_the_same_spine_rows_2023_2024(overlap):
    for s in ("20231", "20241"):
        both, only_lis, only_legiscan = spine_row_parity(overlap, s)
        assert both > 50_000
        assert (only_lis, only_legiscan) == (0, 0)


def test_parity_check_flags_a_feature_that_differs():
    """The parity comparison must be able to fail: perturb one feature on ~2% of rows."""
    if not DB_PATH.exists():
        pytest.skip("no warehouse")
    con = duckdb.connect()
    con.execute(f"ATTACH '{DB_PATH}' AS lis (READ_ONLY)")
    con.execute("CREATE SCHEMA ls")
    con.execute(
        """CREATE TABLE ls.feat_bill_day AS
           SELECT * REPLACE (CASE WHEN hash(bill_key, snapshot_date) % 50 = 0
                                  THEN amendment_count + 1 ELSE amendment_count END
                             AS amendment_count)
           FROM lis.feat_bill_day WHERE session_code IN ('20231', '20241')"""
    )
    parity = {(p.session_code, p.feature): p for p in feature_parity(con)}
    con.close()
    assert not parity[("20231", "amendment_count")].passed
    assert parity[("20231", "amendment_count")].agreement > 0.95
    assert parity[("20231", "current_stage")].n_diff == 0
    assert MIN_FEATURE_PARITY == 0.99  # D-29; never lowered to pass


# ---------------------------------------------------------------------------- spine boundaries


def test_spine_has_no_row_on_or_after_resolution(warehouse):
    n = warehouse.execute(
        """SELECT count(*) FROM spine_bill_day s JOIN label_bill_outcome o USING (bill_key)
           WHERE s.snapshot_date >= o.resolution_date"""
    ).fetchall()[0][0]
    assert n == 0


def test_open_bills_stop_at_the_last_day_of_data(warehouse):
    n = warehouse.execute(
        """SELECT count(*) FROM spine_bill_day s
           JOIN label_bill_outcome o USING (bill_key)
           JOIN dim_session d ON d.session_code = s.session_code
           WHERE o.resolution_date IS NULL AND s.snapshot_date > d.data_through_date"""
    ).fetchall()[0][0]
    assert n == 0


def test_no_row_before_the_bill_existed(warehouse):
    n = warehouse.execute(
        "SELECT count(*) FROM spine_bill_day WHERE snapshot_date < first_seen_date"
    ).fetchall()[0][0]
    assert n == 0


def test_2021_schedule_revision_is_read_only_once_public(warehouse):
    """2021's end moved past Feb 11 once the Governor's call was reported on Feb 4 (D-49).

    Config gives the revised end as Feb 27, an estimate (day 46, the usual length, D-49).

    Before Feb 4 a feature must read the day-1 end; from Feb 4 the revised one. And bills in
    second-chamber committees must not be dropped as "past their deadline" at the old end:
    the audit of 2026-12-20 found the spine falling from 643 to 162 rows on Feb 11.
    """
    s = warehouse.execute(
        """SELECT scheduled_adjournment_date, schedule_revised_on, revised_adjournment_date
           FROM dim_session WHERE session_code = '20211'"""
    ).fetchone()
    old_end, revised_on, new_end = s
    assert old_end < new_end and revised_on < old_end
    ends = dict(
        warehouse.execute(
            """SELECT snapshot_date, max(snapshot_date + days_to_adjournment)
               FROM feat_bill_day WHERE session_code = '20211'
                 AND snapshot_date IN (?::DATE - 1, ?::DATE) GROUP BY 1""",
            [revised_on, revised_on],
        ).fetchall()
    )
    assert ends == {revised_on - timedelta(days=1): old_end, revised_on: new_end}
    before, after = (
        warehouse.execute(
            """SELECT count(*) FROM spine_bill_day
               WHERE session_code = '20211' AND snapshot_date = ?""",
            [day],
        ).fetchone()[0]
        for day in (old_end - timedelta(days=1), old_end)
    )
    assert after >= 0.95 * before


# ---------------------------------------------------------------------------- as-of replays


@dataclass
class DayResult:
    """The full build against one replay, on one day."""

    day: str
    n_full: int
    n_replay: int
    only_full: list[str]
    only_replay: list[str]
    diffs: dict[str, list[tuple]] = field(default_factory=dict)  # column -> examples
    n_diff: dict[str, int] = field(default_factory=dict)
    sources: set[str] = field(default_factory=set)
    prior_non_null: dict[str, int] = field(default_factory=dict)
    # every row of the sessions before d's session, which both builds hold in full
    earlier_rows: tuple[int, int] = (0, 0)  # (full, replay)
    earlier_key_mismatch: int = 0
    earlier_diffs: dict[str, int] = field(default_factory=dict)


def compare_day(full_db: Path, replay_db: Path, day: str, columns: list[tuple[str, str]]):
    """Compare every feature row on `day`: same (bill) set, and each column equal."""
    con = duckdb.connect()
    con.execute(f"ATTACH '{full_db}' AS fu (READ_ONLY)")
    con.execute(f"ATTACH '{replay_db}' AS rp (READ_ONLY)")
    d = f"DATE '{day}'"

    def keys(db: str) -> set[str]:
        sql = f"SELECT bill_key FROM {db}.feat_bill_day WHERE snapshot_date = {d}"
        return {r[0] for r in con.execute(sql).fetchall()}

    full, replay = keys("fu"), keys("rp")
    result = DayResult(
        day, len(full), len(replay), sorted(full - replay)[:20], sorted(replay - full)[:20]
    )
    joined = f"""FROM fu.feat_bill_day a JOIN rp.feat_bill_day b USING (bill_key, snapshot_date)
                 WHERE snapshot_date = {d}"""
    for name, ftype in columns:
        cond = differs(name, ftype)
        n = con.execute(f"SELECT count(*) {joined} AND {cond}").fetchall()[0][0]
        result.n_diff[name] = int(n)
        if n:
            result.diffs[name] = con.execute(
                f"SELECT bill_key, a.{name}, b.{name} {joined} AND {cond} ORDER BY 1 LIMIT 5"
            ).fetchall()
    result.sources = {
        r[0]
        for r in con.execute(
            f"""SELECT DISTINCT b.source FROM rp.feat_bill_day f
                JOIN fu.dim_bill b USING (bill_key) WHERE f.snapshot_date = {d}"""
        ).fetchall()
    }
    for name in PRIOR_FEATURES:
        result.prior_non_null[name] = con.execute(
            f"SELECT count({name}) FROM rp.feat_bill_day WHERE snapshot_date = {d}"
        ).fetchall()[0][0]

    # Earlier sessions: complete in both builds, so every row must match.
    earlier = "session_code < (SELECT max(session_code) FROM rp.dim_session)"
    n = [
        con.execute(f"SELECT count(*) FROM {db}.feat_bill_day WHERE {earlier}").fetchall()[0][0]
        for db in ("fu", "rp")
    ]
    result.earlier_rows = (n[0], n[1])
    result.earlier_key_mismatch = con.execute(
        f"""SELECT count(*) FROM (
               (SELECT bill_key, snapshot_date FROM fu.feat_bill_day WHERE {earlier}
                EXCEPT SELECT bill_key, snapshot_date FROM rp.feat_bill_day WHERE {earlier})
               UNION ALL
               (SELECT bill_key, snapshot_date FROM rp.feat_bill_day WHERE {earlier}
                EXCEPT SELECT bill_key, snapshot_date FROM fu.feat_bill_day WHERE {earlier}))"""
    ).fetchall()[0][0]
    joined_earlier = f"""FROM fu.feat_bill_day a JOIN rp.feat_bill_day b
                          USING (bill_key, snapshot_date) WHERE a.{earlier}"""
    for name, ftype in columns:
        result.earlier_diffs[name] = int(
            con.execute(f"SELECT count(*) {joined_earlier} AND {differs(name, ftype)}").fetchall()[
                0
            ][0]
        )
    con.close()
    return result


def leaking_columns(r: DayResult, columns: list[tuple[str, str]]) -> dict[str, list[tuple]]:
    """The columns whose value on d changed when the future was removed, with examples."""
    return {name: r.diffs[name] for name, _ in columns if r.n_diff[name]}


@pytest.fixture(scope="module")
def replays() -> dict[str, DayResult]:
    """Build the canary full copy, then each replay in turn; compare; delete each replay."""
    if not DB_PATH.exists():
        pytest.skip("no warehouse: run `uv run python -m ingest.build_warehouse` first")
    TEST_DIR.mkdir(parents=True, exist_ok=True)
    full = TEST_DIR / "full_canary.duckdb"
    shutil.copyfile(DB_PATH, full)
    # The full build plus the canary column: only feat_bill_day is rebuilt in the copy.
    assert run_dbt(
        "run",
        "feat_bill_day",
        db_path=full,
        dbt_vars={"inject_canary": True},
        work_dir=TEST_DIR / "full_canary_dbt",
        log_file=TEST_DIR / "full_canary_build.log",
    ), f"canary build failed, see {TEST_DIR / 'full_canary_build.log'}"
    columns = [*active_features(), CANARY, CANARY_NEXT]
    results = {}
    for day in REPLAY_DAYS:
        db = TEST_DIR / f"replay_{day}.duckdb"
        ok = build_variant(db, {"asof_date": day, "inject_canary": True}, select="+feat_bill_day")
        assert ok, f"replay {day} failed, see {db.parent / (db.stem + '_dbt')}"
        results[day] = compare_day(full, db, day, columns)
        db.unlink()
    full.unlink()
    return results


@pytest.mark.slow
@pytest.mark.parametrize("day", list(REPLAY_DAYS), ids=list(REPLAY_DAYS))
def test_replayed_day_has_the_same_rows_as_the_full_build(replays, day):
    """Training/serving parity: the bills forecast on d are the bills live would forecast."""
    r = replays[day]
    assert (r.only_full, r.only_replay) == ([], [])
    assert r.n_full > 0


@pytest.mark.slow
@pytest.mark.parametrize("day", list(REPLAY_DAYS), ids=list(REPLAY_DAYS))
def test_features_unchanged_when_future_events_removed(replays, day):
    """Truncation invariance: every active feature on d is the same without the future."""
    assert leaking_columns(replays[day], active_features()) == {}


@pytest.mark.slow
@pytest.mark.parametrize("day", list(REPLAY_DAYS), ids=list(REPLAY_DAYS))
def test_earlier_sessions_unchanged_when_later_sessions_removed(replays, day):
    """Every row of every session before d's session is identical without the later data."""
    r = replays[day]
    assert r.earlier_rows[0] == r.earlier_rows[1]
    assert r.earlier_key_mismatch == 0
    features = {name for name, _ in active_features()}
    assert {k: v for k, v in r.earlier_diffs.items() if v and k in features} == {}
    # Not vacuous after the first session with features (2016 has no earlier session).
    assert day < "2017" or r.earlier_rows[0] > 10_000


@pytest.mark.slow
def test_replays_cover_both_sources_and_at_least_500_pairs(replays):
    pairs = sum(r.n_full for r in replays.values())
    sources = set().union(*(r.sources for r in replays.values()))
    assert pairs >= 500
    assert {"legiscan", "lis"} <= sources


@pytest.mark.slow
def test_canary_leaky_feature_fails_the_truncation_test(replays):
    """The truncation test's own check, run on the features plus the canary, must fail.

    The canary reads the label, so removing the future changes it. Running the same
    `leaking_columns` check as test_features_unchanged_when_future_events_removed, with the
    canary added to the feature list, must flag the canary and nothing else.
    """
    with_canary = [*active_features(), CANARY, CANARY_NEXT]
    flagged = {day: leaking_columns(r, with_canary) for day, r in replays.items()}
    flagged = {day: set(cols) for day, cols in flagged.items() if cols}
    assert any(CANARY[0] in cols for cols in flagged.values()), (
        "the truncation test did not catch a feature that reads the label"
    )
    # only canaries are ever flagged: no real feature leaks on any replay day
    assert set().union(*flagged.values()) <= {CANARY[0], CANARY_NEXT[0]}


@pytest.mark.slow
def test_canary_later_sessions_column_fails_the_earlier_session_comparison(replays):
    """A column that reads later sessions must change in the earlier-session rows.

    Without this, a broken earlier-session comparison (an empty join, a wrong predicate) would
    pass silently, and that comparison is the guard against features reading later sessions.
    """
    flagged = {day: r.earlier_diffs[CANARY_NEXT[0]] for day, r in replays.items()}
    assert any(n > 0 for n in flagged.values()), flagged
    assert all(r.earlier_diffs[CANARY[0]] == 0 for r in replays.values())


@pytest.mark.slow
@pytest.mark.parametrize("day", DAY_ZERO)
def test_prior_aggregates_equal_a_warehouse_of_earlier_sessions(replays, day):
    """Priors for session S, rebuilt from only the sessions before S, equal the full build.

    On day 0 the replayed warehouse holds the earlier sessions and nothing of S but its
    prefiled bills, so a prior that read S's outcomes (or anything later) would differ.
    """
    r = replays[day]
    assert all(r.n_diff[name] == 0 for name in PRIOR_FEATURES), {
        n: r.diffs.get(n) for n in PRIOR_FEATURES
    }
    # Not vacuous: the priors exist on day 0 for patrons and for bills already in committee.
    assert r.prior_non_null["patron_prior_pass_rate"] > 100
    assert r.prior_non_null["committee_prior_kill_rate"] > 50
