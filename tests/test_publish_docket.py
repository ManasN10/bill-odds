"""The day's dockets on the home page (model/publish.py docket_on). The 2025 session replay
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
