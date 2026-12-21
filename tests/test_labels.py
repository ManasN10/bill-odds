"""Outcome labels (invariant 2, D-01, D-24, D-27, D-31) checked against the built warehouse.

The golden set (tests/fixtures/golden_outcomes.csv) was written by reading each bill's full
action history by hand, not by copying the model's output, so agreement is real evidence that
the label rules do what the decisions say.
"""

import csv
import importlib.util
import sys
from datetime import date
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden_outcomes.csv"

GOLDEN_ROWS = list(csv.DictReader(GOLDEN.open()))

# Every path the label code must handle; the golden set covers each at least once.
REQUIRED_PATHS = {
    "signed",
    "governor_amendments_accepted",
    "veto_sustained",
    "veto_not_overridden",
    "veto_after_reconvened",
    "pbi_origin",
    "pbi_second_chamber",
    "left_in_at_crossover",
    "left_in_at_committee_deadline",
    "stricken",
    "floor_defeated_second_chamber",
    "committee_defeated",
    "incorporated_refid",
    "incorporated_parentheses",
    "incorporated_reverse_lookup",
    "continued_even_year",
    "carryover_left_in",
    "carryover_left_in_provisional",
    "open_live",
    "implicit_crossover_after_table",
    "implicit_adjournment",
    "merged_2021_special_session",
    "merged_2022_special_session",
    "reversed_continuance",
    # added after the Phase 2 review (D-49)
    "veto_sustained_2020_analog",
    "conference_then_amendments_rejected_then_vetoed",
    "governor_amendments_rejected_then_signed",
    "death_after_money_committee_rereferral",
    "committee_substitute_enacted",
}


def _opt_int(v: str) -> int | None:
    return int(v) if v != "" else None


def _opt_date(v: str) -> date | None:
    return date.fromisoformat(v) if v else None


def test_golden_set_covers_every_path_and_era():
    assert len(GOLDEN_ROWS) >= 40
    assert sum(r["source"] == "legiscan" for r in GOLDEN_ROWS) >= 12
    assert {r["path"] for r in GOLDEN_ROWS} >= REQUIRED_PATHS
    assert len({r["bill_key"] for r in GOLDEN_ROWS}) == len(GOLDEN_ROWS)


@pytest.mark.parametrize("row", GOLDEN_ROWS, ids=[r["bill_key"] for r in GOLDEN_ROWS])
def test_golden_outcome_matches_label(warehouse, row):
    got = warehouse.execute(
        """SELECT terminal_class, enacted, policy_enacted, resolution_date, death_stage,
                  chapter_number, incorporated_into, is_vetoed, veto_round
           FROM label_bill_outcome WHERE bill_key = ?""",
        [row["bill_key"]],
    ).fetchone()
    assert got is not None, f"{row['bill_key']} has no label"
    expected = (
        row["terminal_class"],
        _opt_int(row["enacted"]),
        _opt_int(row["policy_enacted"]),
        _opt_date(row["resolution_date"]),
        row["death_stage"] or None,
        _opt_int(row["chapter_number"]),
        row["incorporated_into"] or None,
        row["is_vetoed"] == "true",
        _opt_int(row["veto_round"]),
    )
    assert got == expected, row["evidence"]


def test_every_in_scope_bill_has_exactly_one_terminal_class(warehouse):
    n_scope, n_labels, n_keys = warehouse.execute(
        """SELECT (SELECT count(*) FROM dim_bill WHERE is_in_scope),
                  (SELECT count(*) FROM label_bill_outcome),
                  (SELECT count(DISTINCT bill_key) FROM label_bill_outcome)"""
    ).fetchone()
    assert n_scope == n_labels == n_keys
    bad = warehouse.execute(
        "SELECT count(*) FROM label_bill_outcome WHERE terminal_class IS NULL"
    ).fetchone()[0]
    assert bad == 0


def test_reversed_terminals_resolve_to_final_state(warehouse):
    """D-27: HB496, HB994, SB328 and SB729 (2026) were continued, then revived and enacted."""
    rows = warehouse.execute(
        """SELECT bill_key, terminal_class, n_reversed_terminals FROM label_bill_outcome
           WHERE bill_key IN ('20261:HB496', '20261:HB994', '20261:SB328', '20261:SB729')
           ORDER BY bill_key"""
    ).fetchall()
    assert len(rows) == 4
    assert all(cls == "enacted" and n >= 1 for _, cls, n in rows)


def test_2021_special_session_folds_into_regular_session(warehouse):
    """20211 and 20212 are one session: no 20212 key, each action once, 20212 rows present."""
    n_212_keys = warehouse.execute(
        "SELECT count(*) FROM dim_bill WHERE session_code = '20212'"
    ).fetchone()[0]
    assert n_212_keys == 0
    n_from_special = warehouse.execute(
        """SELECT count(DISTINCT bill_key) FROM fact_bill_event
           WHERE session_code = '20211' AND source_session_code = '20212'"""
    ).fetchone()[0]
    assert n_from_special > 600  # 828 bills appear in both records (RECON); most add rows
    # LegiScan's 20212 copy repeats each continued bill's 20211 history; none may be doubled.
    dup = warehouse.execute(
        """SELECT count(*) FROM (
               SELECT bill_key, event_date, actor_marker, raw_text, count(*) AS n,
                      count(DISTINCT source_session_code) AS n_src
               FROM fact_bill_event WHERE session_code = '20211'
               GROUP BY ALL HAVING n_src > 1 AND n > 1)"""
    ).fetchone()[0]
    assert dup == 0


def test_2021_bills_continued_to_special_session_die_at_its_adjournment(warehouse):
    """A 2021 bill continued to Special Session I and never acted on again died when that
    session adjourned (config special_session_adjournment, D-43), not at the reconvened session.
    """
    ss_end, reconvened = warehouse.execute(
        "SELECT special_session_adjournment, reconvened_date FROM dim_session "
        "WHERE session_code = '20211'"
    ).fetchone()
    assert ss_end is not None and ss_end < reconvened
    rows = warehouse.execute(
        """SELECT l.resolution_date, count(*) FROM label_bill_outcome AS l
           WHERE l.session_code = '20211' AND l.resolution_reason = 'deadline_passed'
             AND l.bill_key IN (SELECT bill_key FROM fact_bill_event
                                WHERE event_type = 'continued_to_special_session')
           GROUP BY 1"""
    ).fetchall()
    assert rows, "expected implicit deaths among 2021 bills continued to Special Session I"
    assert all(d >= ss_end and d < reconvened for d, _ in rows), rows


def test_2021_regular_session_chapters_restored_by_reviewed_corrections(warehouse):
    """LegiScan's 2021 regular-session record lost the governor's action on 8 enrolled bills
    (Acts of Assembly 2021 Regular Session, Chapters 1-8; D-44). With the reviewed corrections,
    every 2021 bill that passed both chambers is enacted, as it must be in a year with no veto.
    """
    passed_both, enacted, vetoed = warehouse.execute(
        """SELECT count(*) FILTER (WHERE l.bill_key IN
                      (SELECT bill_key FROM fact_bill_event WHERE event_type = 'enrolled')),
                  sum(l.enacted),
                  count(*) FILTER (WHERE l.resolution_reason = 'veto_not_overridden')
           FROM label_bill_outcome AS l WHERE l.session_code = '20211'"""
    ).fetchone()
    assert vetoed == 0
    assert enacted == passed_both == 559
    chapters = warehouse.execute(
        "SELECT bill_number, chapter_number FROM label_bill_outcome "
        "WHERE bill_key IN (SELECT bill_key FROM fact_bill_event WHERE source = 'correction') "
        "ORDER BY chapter_number"
    ).fetchall()
    assert [c for _, c in chapters] == list(range(1, 9))


def test_2022_continued_bills_take_outcome_from_special_session(warehouse):
    """D-27.4: the 47 bills continued to 2022 Sp. Sess. I resolve from the 20222 record.
    Two of the 47 are the budget bills HB29 and HB30 (out of scope), so 45 have labels."""
    rows = warehouse.execute(
        """SELECT o.terminal_class, count(*) FROM label_bill_outcome AS o
           WHERE o.bill_key IN (SELECT bill_key FROM fact_bill_event
                                WHERE session_code = '20221'
                                  AND event_type = 'continued_to_special_session')
           GROUP BY 1"""
    ).fetchall()
    counts = dict(rows)
    assert sum(counts.values()) == 45
    assert "continued" not in counts  # a special-session continuation is not "continued"
    assert counts.get("enacted", 0) > 0


def test_odd_year_carryovers_link_to_continued_bills(warehouse):
    """D-24: every odd-year carryover was 'continued' the year before (linked by number)."""
    rows = warehouse.execute(
        """SELECT c.session_code,
                  count(*) AS n,
                  count(*) FILTER (WHERE p.terminal_class = 'continued') AS linked
           FROM label_bill_outcome AS c
           JOIN dim_bill AS b ON b.bill_key = c.bill_key
           LEFT JOIN label_bill_outcome AS p
             ON p.session_code = b.carryover_from_session_code
            AND p.bill_number = c.bill_number
           WHERE c.is_carryover
           GROUP BY 1 ORDER BY 1"""
    ).fetchall()
    by_session = {s: (n, linked) for s, n, linked in rows}
    for s in ("20171", "20191", "20211", "20231", "20251", "20271"):
        n, linked = by_session[s]
        assert linked == n, f"{s}: {n - linked} carryovers without a continued bill in {s[:4]}-1"
    assert by_session["20271"][0] == 429


def test_only_two_carryovers_ever_survived_the_fall_deadline(warehouse):
    """D-24 (corrected 2026-12-20, owner approved): a carryover is alive on day 1 only if its
    resolution comes on or after day 1. Only 2019 SB208 and SB944 (reported in the 2018 interim,
    passed by indefinitely 2019-01-29) ever were; they start on day 0 in the spine."""
    survivors = warehouse.execute(
        """SELECT o.bill_key, o.terminal_class
           FROM label_bill_outcome AS o JOIN dim_session AS d USING (session_code)
           WHERE o.is_carryover AND coalesce(o.resolution_date >= d.day_1, TRUE)
           ORDER BY 1"""
    ).fetchall()
    assert survivors == [("20191:SB208", "failed"), ("20191:SB944", "failed")]
    first_rows = warehouse.execute(
        """SELECT s.bill_key, min(s.snapshot_date) = d.day_1 - 1
           FROM spine_bill_day AS s JOIN dim_session AS d USING (session_code)
           WHERE s.bill_key IN ('20191:SB208', '20191:SB944') GROUP BY s.bill_key, d.day_1"""
    ).fetchall()
    assert sorted(first_rows) == [("20191:SB208", True), ("20191:SB944", True)]


def test_continued_counts_equal_next_year_carryovers(warehouse):
    rows = warehouse.execute(
        """SELECT p.session_code, count(*) FILTER (WHERE p.terminal_class = 'continued'),
                  (SELECT count(*) FROM dim_bill AS b
                   WHERE b.is_in_scope AND b.is_carryover
                     AND b.carryover_from_session_code = p.session_code)
           FROM label_bill_outcome AS p
           WHERE CAST(left(p.session_code, 4) AS INTEGER) % 2 = 0
           GROUP BY 1 ORDER BY 1"""
    ).fetchall()
    for session, continued, carried in rows:
        assert continued == carried, f"{session}: {continued} continued vs {carried} carried over"


@pytest.mark.parametrize(
    ("session", "enacted"), [("20231", 810), ("20241", 843), ("20251", 720), ("20261", 1124)]
)
def test_enacted_counts_match_recon_base_rates(warehouse, session, enacted):
    """docs/RECON.md base-rate table (HB+SB, no budget bills, no carryovers)."""
    got = warehouse.execute(
        """SELECT sum(enacted) FROM label_bill_outcome
           WHERE session_code = ? AND NOT is_carryover""",
        [session],
    ).fetchone()[0]
    assert got == enacted


@pytest.mark.parametrize(("session", "vpap_pct"), [("20211", 57.0), ("20221", 40.0)])
def test_passed_both_chambers_within_three_points_of_vpap(warehouse, session, vpap_pct):
    n, m3 = warehouse.execute(
        """SELECT count(*), count(t.bill_key) FROM label_bill_outcome AS o
           LEFT JOIN label_stage_timeline AS t ON t.bill_key = o.bill_key AND t.milestone = 'M3'
           WHERE o.session_code = ? AND NOT o.is_carryover""",
        [session],
    ).fetchone()
    assert abs(100.0 * m3 / n - vpap_pct) <= 3.0


def test_no_unmapped_in_scope_actions_in_training_sessions(warehouse):
    n = warehouse.execute(
        """SELECT count(*) FROM fact_bill_event AS e JOIN dim_bill AS b USING (bill_key)
           WHERE e.event_type IS NULL AND b.is_in_scope AND e.session_code <> '20271'"""
    ).fetchone()[0]
    assert n == 0


def _load_action_vocab():
    path = REPO_ROOT / "scripts" / "recon" / "action_vocab.py"
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location("action_vocab", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["action_vocab"] = module
    spec.loader.exec_module(module)
    return module


def test_sql_matcher_agrees_with_python_matcher(warehouse):
    """stg_action_match is the SQL twin of scripts/recon/action_vocab.py; they must agree on
    every distinct action string in the warehouse (normalized text and chosen pattern)."""
    vocab = _load_action_vocab()
    patterns = vocab.load_patterns()
    rows = warehouse.execute(
        "SELECT marker, action_text, normalized_text, matched_pattern FROM stg_action_match"
    ).fetchall()
    mismatches = []
    for marker, text, sql_norm, sql_pattern in rows:
        py_marker, py_norm = vocab.normalize(f"{marker} {text}" if marker else text)
        hit = vocab.match_action(patterns, py_marker, py_norm)
        py_pattern = hit["pattern"] if hit else None
        if (py_norm, py_pattern) != (sql_norm, sql_pattern):
            mismatches.append((marker, text, sql_norm, py_norm, sql_pattern, py_pattern))
    assert not mismatches, mismatches[:5]
