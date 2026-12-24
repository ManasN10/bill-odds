"""The daily movers draft (prompt 07, section 7.4): biggest moves of the day, each with the
recorded actions that explain it, in one neutral template. A file only."""

from __future__ import annotations

import datetime as dt
import re

import duckdb
import pytest

from pipeline import audit, movers

META = {"model_version": "v1.0.0", "session_code": "20271"}
T = dt.datetime(2027, 1, 21, 3, 17, tzinfo=dt.UTC)


def row(n, p):
    return {
        "bill_key": f"20271:HB{n}",
        "status": "open",
        "current_stage": 0,
        "p_law": p,
        "p1": 0.5,
        "p2": None,
        "p3": None,
        "p4": None,
    }


@pytest.fixture
def setup(tmp_path):
    a = tmp_path / "audit"
    audit.write(
        a,
        [row(1, 0.30), row(2, 0.50), row(3, 0.20), row(4, 0.60)],
        META | {"as_of": "2027-01-19"},
        T - dt.timedelta(days=1),
    )
    audit.write(
        a,
        [row(1, 0.31), row(2, 0.10), row(3, 0.45), row(4, 0.62)],
        META | {"as_of": "2027-01-20"},
        T,
    )
    con = duckdb.connect(str(tmp_path / "w.duckdb"))
    con.execute(
        "CREATE TABLE fact_bill_event (bill_key VARCHAR, event_date DATE, "
        "event_seq INTEGER, raw_text VARCHAR)"
    )
    con.executemany(
        "INSERT INTO fact_bill_event VALUES (?, ?, ?, ?)",
        [
            [
                "20271:HB2",
                dt.date(2027, 1, 20),
                1,
                "Passed by indefinitely in Courts of Justice (9-Y 6-N)",
            ],
            ["20271:HB3", dt.date(2027, 1, 19), 1, "Assigned sub: Civil"],  # before: not counted
            ["20271:HB3", dt.date(2027, 1, 20), 2, "Reported from Courts of Justice (12-Y 3-N)"],
        ],
    )
    con.close()
    return a, tmp_path / "w.duckdb"


def test_the_biggest_moves_of_the_day_in_order_above_five_points(setup):
    prev, today, top = movers.moves(setup[0])
    assert (prev, today) == ("2027-01-19", "2027-01-20")
    assert [m["bill_key"] for m in top] == ["20271:HB2", "20271:HB3"]  # HB1, HB4 under 5 points


def test_the_draft_names_the_action_in_between_in_one_neutral_template(setup, tmp_path):
    out = tmp_path / "social"
    assert (
        movers.main(["--audit-dir", str(setup[0]), "--db", str(setup[1]), "--out", str(out)]) == 0
    )
    text = (out / "movers-2027-01-20.md").read_text()
    assert "# Movers as of January 20, 2027" in text and "not posted" in text
    assert (
        "- HB2: its chance of becoming law fell from 50% to 10%, after \u201cPassed by "
        "indefinitely in Courts of Justice (9-Y 6-N)\u201d (Jan 20)."
    ) in text
    assert "rose from 20% to 45%, after \u201cReported from Courts of Justice" in text
    assert "Assigned sub" not in text  # dated before the previous day's snapshot
    loaded = (
        r"\b(kill|killed|win|lose|lost|victory|defeat(ed)?|blocked|radical|extreme|"
        r"democrat|republican|liberal|conservative|surge|plunge|crush)"
    )
    assert not re.search(loaded, text, re.IGNORECASE)


def test_a_move_without_a_recorded_action_says_so():
    m = {"bill_key": "20271:HB9", "before": 0.4, "after": 0.5, "move": 0.1}
    s = movers.sentence(m, "Short title", [])
    assert s.startswith("- HB9 (Short title): its chance of becoming law rose from 40% to 50%.")
    assert "No action was recorded" in s


def test_nothing_to_draft_until_two_days_exist(tmp_path):
    a = tmp_path / "audit"
    audit.write(a, [row(1, 0.3)], META | {"as_of": "2027-01-19"}, T)
    assert movers.moves(a) is None
    assert movers.pct(0.004) == "<1%" and movers.pct(0.996) == ">99%"
