"""Tests for the Phase 0 recon helpers and the v0 action-pattern seed.

They protect the pieces Phase 1 will reuse: History string normalization, the LIS date
parser (three formats seen so far), and the shape of sql/seeds/action_patterns.csv.
"""

from __future__ import annotations

import csv
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "recon"))

from action_vocab import load_patterns, match_action, normalize  # noqa: E402
from lis_io import parse_date, read_csv  # noqa: E402

PATTERNS = ROOT / "sql" / "seeds" / "action_patterns.csv"
MILESTONES = {"M1", "M2", "M3", "M4", "none"}
TERMINALS = {"enacted", "failed", "incorporated", "continued", "none"}


def _patterns() -> list[dict[str, str]]:
    with PATTERNS.open() as fh:
        return list(csv.DictReader(fh))


def _first_match(desc: str) -> dict[str, str] | None:
    # Uses the real matcher, so the tests break if its chamber_scope rules change.
    marker, norm = normalize(desc)
    return match_action(load_patterns(), marker, norm)


def test_normalize_strips_chamber_marker_and_masks_tallies():
    marker, norm = normalize("H  Reported from Labor and Commerce (12-Y 10-N)")
    assert marker == "H"
    assert norm == "Reported from Labor and Commerce <VOTE>"


def test_normalize_masks_bills_drafts_and_dates():
    _, norm = normalize("H Prefiled and ordered printed; offered 01/11/23 23100678D")
    assert norm == "Prefiled and ordered printed; offered <DATE> <DOC>"
    _, norm = normalize("H Incorporated by Courts of Justice (HB1380-Campbell, R.R.)")
    assert norm == "Incorporated by Courts of Justice (<BILL>-Campbell, R.R.)"


def test_normalize_handles_bare_marker():
    assert normalize("H") == ("H", "")


def test_parse_date_reads_every_lis_format():
    assert parse_date("02/13/24") == date(2024, 2, 13)  # legacy
    assert parse_date("2024-02-13T00:00:00") == date(2024, 2, 13)  # blob 2024
    assert parse_date("2/3/2026") == date(2026, 2, 3)  # blob 2025+
    assert parse_date("  ") is None
    assert parse_date("not a date") is None


def test_action_patterns_seed_has_valid_rows():
    rows = _patterns()
    assert rows, "seed is empty"
    for r in rows:
        re.compile(r["pattern"])
        assert r["milestone"] in MILESTONES, r
        assert r["terminal_class"] in TERMINALS, r
        assert r["is_vote_bearing"] in {"true", "false"}, r


def test_terminal_actions_map_to_the_right_class():
    cases = {
        "G Approved by Governor-Chapter 350 (effective 7/1/26)": "enacted",
        "Approved by Governor - Chapter 12 (effective - see bill)": "enacted",
        "H Enacted, Chapter 800 (effective 7/1/24)": "enacted",
        "H Left in Committee Appropriations": "failed",
        "S Passed by indefinitely in Judiciary (9-Y 6-N)": "failed",
        "H Incorporated by Education (HB894-Sullivan)  (Voice Vote)": "incorporated",
        "H Continued to next session in Rules (Voice Vote)": "continued",
        "S Continued to 2023 in Finance and Appropriations (15-Y 0-N)": "continued",
        "H Continued  pursuant to House Rule 22 to 2027 in Courts of Justice": "continued",
        "H House sustained Governor's veto": "failed",
    }
    for desc, terminal in cases.items():
        p = _first_match(desc)
        assert p is not None, desc
        assert p["terminal_class"] == terminal, (desc, p["event_type"])


def test_delays_and_vetoes_are_not_terminal():
    # A continuation to a special session is not terminal either (D-35): the bill goes on in
    # the special session under the same number and takes its outcome from there (D-27.4).
    for desc in (
        "H Continued to 2026 Sp. Sess. 1 pursuant to HJR 316",
        "S Continued to 2021 Sp. Sess. 1 in Transportation (15-Y 0-N)",
        "H Continued to Special Session 1 in Courts of Justice by voice vote",
        "H Passed by for the day",
        "G Vetoed by Governor",
        "H Tabled in Appropriations (12-Y 9-N)",
    ):
        p = _first_match(desc)
        assert p is not None, desc
        assert p["terminal_class"] == "none", (desc, p["event_type"])


def test_unmarked_governor_rows_still_match_governor_patterns():
    # New-era governor actions carry no chamber marker; they must still be enactments.
    p = _first_match("Approved by Governor-Chapter 350 (effective 7/1/26)")
    assert p is not None and p["event_type"] == "governor_approved"


def test_read_csv_strips_quoted_header_names(tmp_path):
    # Blob 20241 History really has this header: quotes and spaces inside the names.
    f = tmp_path / "HISTORY.CSV"
    f.write_text(
        'Bill_id,History_date, "History_description", "History_refid"\n'
        '"HB1","2024-01-18T00:00:00","H Reported from Labor and Commerce (12-Y 10-N)",""\n'
    )
    rows = read_csv(f)
    assert rows[0]["History_description"].startswith("H Reported")


def test_reconsideration_is_its_own_non_terminal_event():
    # 2026 HB496 was continued, then reconsidered a week later and enacted. The reconsideration
    # must be visible as an event (not lumped into "procedural") and must not end the bill.
    for desc in (
        "H Reconsidered by Counties, Cities and Towns",
        "H Reconsidered by Counties, Cities and Towns (Voice Vote)",
    ):
        p = _first_match(desc)
        assert p is not None, desc
        assert p["event_type"] == "reconsidered", (desc, p["event_type"])
        assert p["terminal_class"] == "none", desc
