"""Votes (D-29, D-32, D-41) and committees (D-40), read from the built warehouse."""

import pytest


def test_vote_without_roll_call_keeps_counts_and_has_no_party_data(warehouse):
    rows = warehouse.execute(
        "SELECT count(*), count(yeas), count(nays), count(d_yea), count(is_party_line) "
        "FROM fact_vote WHERE NOT has_roll_call"
    ).fetchall()[0]
    n, n_yeas, n_nays, n_party, n_line = rows
    assert n > 0  # the case exists (2025 has unmatched History votes, D-32)
    assert n_yeas == n_nays == n
    assert n_party == n_line == 0


def test_vote_record_line_is_not_counted_twice(warehouse):
    # Legacy LIS and LegiScan write one floor vote as "Passed House (75-Y 24-N)" plus "VOTE: ...
    # (75-Y 24-N)". Within a (bill, date, chamber, tally) group the k-th action and the k-th
    # record line are one vote, so the group holds max(actions, record lines) votes; extra
    # record lines are real separate votes (2024 HB30 has six budget-amendment votes at 54-45).
    bad = warehouse.execute(
        "WITH ev AS ("
        "  SELECT bill_key, event_date, chamber, tally_yes, tally_no,"
        "         count(*) FILTER (WHERE event_type <> 'vote_record') AS n_actions,"
        "         count(*) FILTER (WHERE event_type = 'vote_record') AS n_records"
        "  FROM fact_bill_event WHERE tally_yes IS NOT NULL AND tally_no IS NOT NULL"
        "   AND chamber IN ('H', 'S') GROUP BY ALL),"
        " fv AS (SELECT bill_key, event_date, chamber, yeas AS tally_yes, nays AS tally_no,"
        "        count(*) AS n_votes FROM fact_vote GROUP BY ALL) "
        "SELECT count(*) FROM ev JOIN fv USING (bill_key, event_date, chamber, tally_yes, tally_no)"
        " WHERE n_votes <> greatest(n_actions, n_records)"
    ).fetchall()[0][0]
    assert bad == 0


@pytest.mark.parametrize("session_code", ["20161", "20201", "20231", "20261"])
def test_roll_call_counts_match_text_tally(warehouse, session_code):
    agree = warehouse.execute(
        "SELECT avg((roll_yea = yeas AND roll_nay = nays)::INT) FROM fact_vote "
        "WHERE has_roll_call AND session_code = ?",
        [session_code],
    ).fetchall()[0][0]
    assert agree >= 0.98


def test_party_line_definition(warehouse):
    # is_party_line: >= 90% of each party on opposite sides; check a recomputation.
    bad = warehouse.execute(
        "SELECT count(*) FROM fact_vote WHERE is_party_line IS NOT NULL AND is_party_line <> ("
        " (d_yea >= 0.9 * (d_yea + d_nay) AND r_nay >= 0.9 * (r_yea + r_nay)) OR"
        " (d_nay >= 0.9 * (d_yea + d_nay) AND r_yea >= 0.9 * (r_yea + r_nay)))"
    ).fetchall()[0][0]
    assert bad == 0


@pytest.mark.parametrize(
    ("chamber", "name", "family_key"),
    [
        ("S", "Judiciary", "S:Courts of Justice"),
        ("S", "Courts of Justice", "S:Courts of Justice"),
        ("H", "Health, Welfare and Institutions", "H:Health and Human Services"),
        ("H", "Health and Human Services", "H:Health and Human Services"),
        ("H", "Militia, Police and Public Safety", "H:Public Safety"),
        ("S", "Finance", "S:Finance and Appropriations"),
    ],
)
def test_committee_renames_share_a_family(warehouse, chamber, name, family_key):
    got = warehouse.execute(
        "SELECT committee_family_key FROM dim_committee_crosswalk "
        "WHERE chamber = ? AND committee_name = ?",
        [chamber, name],
    ).fetchall()
    assert got == [(family_key,)]


def test_money_committees_are_the_three(warehouse):
    got = warehouse.execute(
        "SELECT DISTINCT committee_family_key FROM dim_committee WHERE is_money_committee "
        "ORDER BY 1"
    ).fetchall()
    assert got == [("H:Appropriations",), ("H:Finance",), ("S:Finance and Appropriations",)]


def test_rereferral_to_money_committee_is_resolved_in_every_era(warehouse):
    # "Rereferred to Finance and Appropriations" (Senate) and "Rereferred to Appropriations"
    # (House) resolve to a money committee in every training session.
    rows = warehouse.execute(
        "SELECT e.session_code, count(*) FROM fact_bill_event e "
        "JOIN dim_committee_crosswalk x ON x.chamber = e.chamber "
        " AND x.committee_name = e.committee_name "
        "WHERE e.event_type = 'rereferred' AND x.is_money_committee GROUP BY 1"
    ).fetchall()
    sessions = {r[0] for r in rows}
    assert {"20161", "20191", "20211", "20231", "20251", "20261"} <= sessions
