"""Two publish helpers the 2025 replay and the launch audit found broken (D-67). The day's
dockets on the home page (model/publish.py docket_on). The 2025 session replay
stopped on Jan 19 here: Senate docket rows carry no docket number, `arg_min(name, docket_no)`
skipped them, and a bill whose only row had none got no committee (D-67)."""

from __future__ import annotations

import datetime as dt

import duckdb
import pytest

from model import publish

DAY = dt.date(2025, 1, 20)


@pytest.fixture
def con():
    c = duckdb.connect()
    c.execute("""CREATE TABLE dim_committee (session_code VARCHAR, committee_family_key VARCHAR,
                 committee_name VARCHAR, chamber VARCHAR)""")
    c.execute("""CREATE TABLE fact_docket (session_code VARCHAR, bill_key VARCHAR,
                 committee_family_key VARCHAR, meeting_date DATE, docket_no INTEGER)""")
    c.execute("""INSERT INTO dim_committee VALUES
                 ('20251', 'S:courts', 'Courts of Justice', 'S'),
                 ('20251', 'H:educ', 'Education', 'H'),
                 ('20251', 'H:approp', 'Appropriations', 'H')""")
    c.execute(
        """INSERT INTO fact_docket VALUES
           ('20251', '20251:SB978', 'S:courts', ?, NULL),   -- a Senate row: no number
           ('20251', '20251:HB10', 'H:educ', ?, 4),
           ('20251', '20251:HB10', 'H:approp', ?, 2),        -- two dockets: the lower number
           ('20251', '20251:HB11', 'H:approp', ?, NULL),
           ('20251', '20251:HB11', 'H:educ', ?, 7)           -- a numbered row before none
        """,
        [DAY] * 5,
    )
    yield c
    c.close()


def test_a_docket_row_with_no_number_still_names_its_committee(con):
    got = {k: (c.name, c.chamber) for k, c in publish.docket_on(con, "20251", DAY)}
    assert got == {
        "20251:HB10": ("Appropriations", "House"),
        "20251:HB11": ("Education", "House"),
        "20251:SB978": ("Courts of Justice", "Senate"),
    }


def test_another_day_has_no_docket(con):
    assert publish.docket_on(con, "20251", DAY + dt.timedelta(days=1)) == []


def test_a_summary_is_shown_without_html_entities():
    """21 of the 2027 bill pages showed "&nbsp;" in their official summary (the launch audit,
    D-67): LIS writes entities and the warehouse keeps them as written."""
    raw = "Defines 'trigger&nbsp;activator'. This bill is identical to SB 886.&nbsp; A &amp; B"
    assert publish.display_text(raw) == (
        "Defines 'trigger activator'. This bill is identical to SB 886. A & B"
    )


def test_summaries_on_the_page_are_decoded():
    c = duckdb.connect()
    c.execute("""CREATE TABLE fact_bill_version AS SELECT * FROM (VALUES
        ('20271:HB1', '20271', 'summary', 'introduced', 'Sets a fee.&nbsp;'),
        ('20271:HB1', '20271', 'summary', 'passed_house', 'Sets a&nbsp; fee of $5.')
        ) t(bill_key, session_code, version_kind, version_stage, summary_plain)""")
    got = publish.summaries(c, "20271")["20271:HB1"]
    assert (got.introduced, got.latest) == ("Sets a fee.", "Sets a fee of $5.")
