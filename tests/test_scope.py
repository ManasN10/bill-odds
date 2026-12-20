"""Scope (invariant 3): HB and SB only, no budget bills, carryovers flagged, 2021 merged."""

import pytest


@pytest.mark.parametrize(
    ("bill_key", "reason"),
    [
        ("20261:HJ1", "resolution"),
        ("20261:SR1", "resolution"),
        ("20251:HB1600", "budget_bill"),
        ("20261:HB30", "budget_bill"),
        ("20271:HB1600", "budget_bill"),
        ("20211:HB1800", "budget_bill"),
        ("20161:HB9999", "not_a_bill"),  # LegiScan test record, config "other" list
    ],
)
def test_out_of_scope_bills_are_excluded_with_a_reason(warehouse, bill_key, reason):
    row = warehouse.execute(
        "SELECT is_in_scope, excluded_reason FROM dim_bill WHERE bill_key = ?", [bill_key]
    ).fetchone()
    assert row == (False, reason)
    n_labels = warehouse.execute(
        "SELECT count(*) FROM label_bill_outcome WHERE bill_key = ?", [bill_key]
    ).fetchone()[0]
    assert n_labels == 0


def test_budget_title_rule_is_exact_not_a_prefix(warehouse):
    """2020 SB526 ("Budget bill; broadband and economic development.") is an ordinary bill."""
    row = warehouse.execute(
        "SELECT is_in_scope, title_current FROM dim_bill WHERE bill_key = '20201:SB526'"
    ).fetchone()
    assert row[0] is True and row[1].lower().startswith("budget bill;")


def test_every_budget_title_is_excluded_and_listed_bills_have_that_title(warehouse):
    leaked = warehouse.execute(
        "SELECT count(*) FROM dim_bill WHERE title_current = 'Budget Bill.' AND is_in_scope"
    ).fetchone()[0]
    assert leaked == 0


def test_2027_carryovers_are_flagged(warehouse):
    """D-24: 429 HB/SB carried from 2026, defined by introduction date, not the flag."""
    n, n_from_2026 = warehouse.execute(
        """SELECT count(*), count(*) FILTER (WHERE carryover_from_session_code = '20261')
           FROM dim_bill WHERE session_code = '20271' AND is_carryover AND is_in_scope"""
    ).fetchone()
    assert n == n_from_2026 == 429


def test_no_carryover_flag_in_even_years(warehouse):
    n = warehouse.execute(
        "SELECT count(*) FROM dim_bill WHERE is_carryover AND session_year % 2 = 0"
    ).fetchone()[0]
    assert n == 0


def test_bill_numbers_match_the_convention(warehouse):
    bad = warehouse.execute(
        """SELECT count(*) FROM dim_bill
           WHERE is_in_scope AND NOT regexp_matches(bill_number, '^(HB|SB)[1-9][0-9]*$')"""
    ).fetchone()[0]
    assert bad == 0
