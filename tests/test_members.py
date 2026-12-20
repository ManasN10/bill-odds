"""Member identity and party (D-25): crosswalk, party spot-check, majority party, patrons.

These read the built warehouse (the `warehouse` fixture skips when it is missing).
"""

import pytest

from ingest.run import legiscan_tables_for
from ingest.to_parquet import LEGISCAN_PEOPLE_ONLY, LEGISCAN_TABLES

# Official party of the 10 spot-check members, read from the House member pages and the Senate
# roster on 2026-12-17 (docs/RECON.md, "Party spot-check against the official rosters").
OFFICIAL_PARTY_2027 = {
    "H0266": "D",
    "H0328": "R",
    "H0351": "D",
    "H0372": "D",
    "H0389": "D",
    "H0408": "D",
    "S0019": "D",
    "S0067": "D",
    "S0132": "R",
    "S0135": "D",
}


def test_party_sessions_load_people_only():
    # 2025 and 2026 are fetched for member party only; 2016-2024 load every table.
    assert legiscan_tables_for("20251") == LEGISCAN_PEOPLE_ONLY
    assert legiscan_tables_for("20261") == LEGISCAN_PEOPLE_ONLY
    assert legiscan_tables_for("20201") == LEGISCAN_TABLES


def test_spot_check_members_have_official_party(warehouse):
    rows = warehouse.execute(
        "SELECT x.member_id, m.party FROM dim_member_crosswalk x "
        "JOIN dim_member m ON m.session_code = '20271' "
        " AND m.person_key = coalesce(CAST(x.people_id AS VARCHAR), 'lis:' || x.member_id) "
        "WHERE x.member_id IN ?",
        [list(OFFICIAL_PARTY_2027)],
    ).fetchall()
    assert dict(rows) == OFFICIAL_PARTY_2027


def test_every_lis_member_resolves_to_one_person(warehouse):
    unmatched = warehouse.execute(
        "SELECT member_id FROM dim_member_crosswalk WHERE match_method = 'unmatched'"
    ).fetchall()
    assert unmatched == []


@pytest.mark.parametrize(
    ("member_id", "people_id"),
    [
        ("H0322", 21446),  # Don Scott, not Phillip Scott (same surname, same chamber)
        ("H0342", 22995),  # Phillip Scott
        ("S0116", 19473),  # Emily M. Jordan = LegiScan "Emily Brewer" (reviewed seed)
        ("H0273", 17709),  # Lamont Bagby: LIS House 2023, LegiScan already Senate
        ("S0080", 712),  # David W. Marsden = LegiScan "Dave Marsden"
    ],
)
def test_crosswalk_resolves_known_hard_cases(warehouse, member_id, people_id):
    got = warehouse.execute(
        "SELECT people_id FROM dim_member_crosswalk WHERE member_id = ?", [member_id]
    ).fetchall()
    assert got == [(people_id,)]


def test_2017_senate_replacements_do_not_flip_majority(warehouse):
    # LegiScan's 2017 Senate list has 44 people (22 D, 22 R) for 40 seats; weighting by
    # roll-call votes cast must still give the Republican majority of config.
    n = warehouse.execute(
        "SELECT count(*) FROM dim_member WHERE session_code = '20171' AND chamber = 'S'"
    ).fetchall()[0][0]
    assert n == 44
    by_party = dict(
        warehouse.execute(
            "SELECT m.party, count(*) FROM stg_roll_call_votes v "
            "JOIN dim_member m ON m.session_code = v.roll_session_code "
            " AND m.person_key = v.member_key "
            "WHERE v.roll_source = 'legiscan' AND v.roll_session_code = '20171' "
            " AND m.chamber = 'S' AND v.position IN ('yea', 'nay', 'abstain') GROUP BY 1"
        ).fetchall()
    )
    assert by_party["R"] > by_party["D"]


def test_successor_chief_patron_is_not_the_filing_patron(warehouse):
    # 2023 SB1322: Jennifer McClellan (LegiScan 718) filed it; Ghazala Hashmi took it over
    # when McClellan left for Congress.
    rows = warehouse.execute(
        "SELECT person_key, patron_role FROM fact_patron WHERE bill_key = '20231:SB1322' "
        "AND patron_role IN ('chief_patron', 'successor_chief_patron') ORDER BY patron_role"
    ).fetchall()
    assert rows == [("718", "chief_patron"), ("21451", "successor_chief_patron")]
    chief = warehouse.execute(
        "SELECT chief_patron_id FROM dim_bill WHERE bill_key = '20231:SB1322'"
    ).fetchall()
    assert chief == [("718",)]


def test_carried_forward_rows_are_the_four_missing_2027_delegates(warehouse):
    # LegiScan's 2027 list lacks four sitting delegates; their 2026 record is carried forward
    # and flagged (D-39, D-43). Any other carried row means LegiScan dropped someone new.
    rows = warehouse.execute(
        "SELECT session_code, person_name, party_source FROM dim_member "
        "WHERE is_carried_forward ORDER BY person_name"
    ).fetchall()
    assert [r[1] for r in rows] == ["Andrew Rice", "Don Scott", "Kirk McPike", "Luke Torian"]
    assert {(r[0], r[2]) for r in rows} == {("20271", "legiscan_prior_session")}


def test_speaker_vote_h0000_has_party_on_every_roll_call(warehouse):
    # The Speaker's vote is recorded as H0000 in 2023-2024 Vote.csv; its party comes from one
    # sourced override row per session (D-43), so no member vote is left without a party.
    unmatched = warehouse.execute(
        "SELECT coalesce(sum(n_members_unmatched), 0) FROM fact_vote"
    ).fetchone()[0]
    assert unmatched == 0
    overrides = warehouse.execute(
        "SELECT session_code, party FROM member_party_overrides "
        "WHERE person_key = 'lis:H0000' ORDER BY session_code"
    ).fetchall()
    assert overrides == [("20231", "R"), ("20241", "D")]
