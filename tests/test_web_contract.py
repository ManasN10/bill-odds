"""The Python side of the website's data contract (D-51).

The website's side is `web/src/lib/contract.test.ts`; both read `contracts/web/`.
"""

import datetime as dt
import json
import sys
from dataclasses import asdict

import jsonschema
import pytest
from pydantic import ValidationError

from model import publish
from model import web_contract as wc
from model.baselines import load_rates
from model.score_live import live_session_code, score_session

sys.path.insert(0, str(publish.REPO_ROOT / "scripts"))
import gen_web_contracts  # noqa: E402

EXAMPLE_SCHEMA = {
    "bill_open": "bill",
    "bill_resolved": "bill",
    "bill_awaiting": "bill",
    "bills_index": "bills_index",
    "home": "home",
    "committees": "committees",
    "committee": "committee",
    "legislators": "legislators",
    "legislator": "legislator",
    "scorecard": "scorecard",
    "meta": "meta",
    "status": "status",
    "digest": "digest",
}


def test_committed_schemas_and_examples_match_the_models():
    """contracts/web/ is generated from model/web_contract.py and must never drift from it."""
    stale = [p for p, text in gen_web_contracts.outputs().items() if p.read_text() != text]
    assert stale == [], "run: uv run python scripts/gen_web_contracts.py"


@pytest.mark.parametrize("example", sorted(EXAMPLE_SCHEMA))
def test_examples_validate_against_the_committed_schema(example):
    data = json.loads((publish.CONTRACTS_DIR / "examples" / f"{example}.json").read_text())
    publish.validators()[EXAMPLE_SCHEMA[example]].validate(data)


@pytest.mark.parametrize(
    ("p", "shown", "tier"),
    [(0.001, 1, "long_shot"), (0.295, 30, "toss_up"), (0.2949, 29, "long_shot"),
     (0.695, 70, "likely"), (0.6949, 69, "toss_up"), (0.999, 99, "likely")],
)  # fmt: skip
def test_tier_follows_the_whole_percentage_the_reader_sees(p, shown, tier):
    """Half-up rounding as on the site; a bill shown as 70% is Likely, never Toss-up."""
    assert wc.percent(p) == shown
    assert wc.tier(p) == tier


def test_contract_rejects_bad_payloads():
    row = json.loads((publish.CONTRACTS_DIR / "examples" / "bills_index.json").read_text())
    check = publish.validators()["bills_index"]
    for broken in (
        {**row["bills"][0], "p_law": 1.0},  # certainty is never a forecast
        {**row["bills"][0], "extra": 1},  # unknown keys are rejected
        {k: v for k, v in row["bills"][0].items() if k != "patron_party"},  # keys always present
        {**row["bills"][0], "bill_number": "HJ1"},  # resolutions are out of scope
    ):
        with pytest.raises(jsonschema.ValidationError):
            check.validate({**row, "bills": [broken]})
        with pytest.raises(ValidationError):
            wc.BillIndex.model_validate({**row, "bills": [broken]})


@pytest.fixture(scope="module")
def payloads(warehouse):
    session = live_session_code()
    as_of, scores = score_session(warehouse, session, load_rates())
    scored = {"model": "baseline2", "model_version": "baseline2-v0", "session_code": session,
              "as_of": as_of.isoformat(), "scores": [asdict(s) for s in scores]}  # fmt: skip
    now = dt.datetime(2026, 12, 21, tzinfo=dt.UTC)
    return publish.build_payloads(warehouse, scored, now, now)


def test_a_bill_is_in_exactly_one_state():
    """Open with a forecast, awaiting its record with a deadline, or resolved with an outcome:
    never a mix (the JSON Schema cannot say this; the model refuses it before any write)."""
    ex = publish.CONTRACTS_DIR / "examples"
    open_bill = json.loads((ex / "bill_open.json").read_text())
    waiting = json.loads((ex / "bill_awaiting.json").read_text())
    deadline = {"deadline": "crossover", "deadline_date": "2027-02-09"}
    for broken in (
        {**open_bill, "awaiting": deadline},  # a forecast and a passed deadline
        {**open_bill, "status": "awaiting_record", "awaiting": deadline},  # still has p_law
        {**waiting, "awaiting": None},  # awaiting, but no deadline named
        {**waiting, "status": "failed"},  # "failed" with no outcome: never call it failed
        {**waiting, "drivers": open_bill["drivers"]},  # reasons for a forecast it lacks
    ):
        with pytest.raises(ValidationError):
            wc.BillDetail.model_validate(broken)


@pytest.mark.parametrize(
    ("stage", "today", "expected"),
    [("origin_chamber", dt.date(2027, 2, 10), "crossover"),
     ("second_chamber", dt.date(2027, 3, 1), "adjournment"),
     ("conference", dt.date(2027, 3, 30), "enrollment"),
     ("origin_chamber", dt.date(2027, 5, 8), None),  # outcomes settled: not passed
     ("governor", dt.date(2027, 6, 1), "governor")],  # can still become law unsigned
)  # fmt: skip
def test_a_deadline_death_with_no_record_awaits_it(stage, today, expected):
    b = {"resolution_reason": "deadline_passed", "death_stage": stage,
         "resolution_date": dt.date(2027, 2, 9)}  # fmt: skip
    got = publish.awaiting_record(b, today, settled=dt.date(2027, 5, 7))
    assert (got.deadline if got else None) == expected


def test_a_recorded_failure_is_not_awaiting_anything():
    b = {"resolution_reason": "left_in_committee", "death_stage": "origin_chamber",
         "resolution_date": dt.date(2027, 2, 9)}  # fmt: skip
    assert publish.awaiting_record(b, dt.date(2027, 2, 10), settled=dt.date(2027, 5, 7)) is None


def test_the_24_hour_change_needs_both_days():
    d = dt.date(2027, 1, 20)
    assert publish.change_24h([("2027-01-19", 0.30), ("2027-01-20", 0.36)], d) == pytest.approx(
        0.06
    )
    # Before day 1 the forecasts are weekly: no change is called a 24-hour change.
    assert publish.change_24h([("2027-01-13", 0.30), ("2027-01-20", 0.36)], d) is None
    assert publish.change_24h([("2027-01-19", 0.30)], d) is None


def test_every_in_scope_live_bill_gets_a_valid_page(payloads, warehouse):
    n = warehouse.execute(
        "SELECT count(*) FROM dim_bill WHERE session_code = ? AND is_in_scope",
        [live_session_code()],
    ).fetchone()[0]
    index = payloads["bills/index.json"]
    assert len(index.bills) == n == sum(k.startswith("bills/") for k in payloads) - 1
    assert "home.json" in payloads and payloads["meta.json"].preview is None
    checks = publish.validators()
    for rel, model in payloads.items():
        checks[publish.schema_name(rel)].validate(json.loads(publish.serialize(model)))


def test_resolved_bills_show_an_outcome_and_open_bills_a_probability(payloads):
    for model in payloads.values():
        if not isinstance(model, wc.BillDetail):
            continue
        if model.status == "open":
            assert model.p_law is not None and model.outcome is None and model.trajectory
        elif model.status == "awaiting_record":
            assert model.p_law is None and model.awaiting is not None and model.outcome is None
        else:
            assert model.p_law is None and model.tier is None
            assert model.outcome is not None and model.outcome.status == model.status


def test_write_tree_swaps_in_a_complete_tree(payloads, tmp_path):
    target = tmp_path / "data"
    target.mkdir()
    (target / "stale.json").write_text("{}")
    publish.write_tree(payloads, target)
    written = {str(p.relative_to(target)) for p in target.rglob("*.json")}
    assert written == set(payloads)  # the old file is gone: the tree was replaced, not merged
    assert sorted(p.name for p in tmp_path.iterdir()) == ["data"]  # no staging leftovers


def test_chart_markers_run_from_filing_to_law_in_order(warehouse):
    """An enacted 2025 bill's markers: oldest first, one per kind and day, ending with the law,
    and none after the day asked for."""
    key, enacted_on = warehouse.execute(
        """SELECT bill_key, resolution_date FROM label_bill_outcome
           WHERE session_code = '20251' AND terminal_class = 'enacted'
           ORDER BY bill_key LIMIT 1"""
    ).fetchone()
    events = publish.bill_events(warehouse, "20251", enacted_on)[key]
    kinds = [e.kind for e in events]
    assert kinds[0] in ("filed", "referred") and "law" in kinds
    assert [e.date for e in events] == sorted(e.date for e in events)
    assert len({(e.date, e.kind) for e in events}) == len(events)
    earlier = publish.bill_events(warehouse, "20251", enacted_on - dt.timedelta(days=1))[key]
    assert "law" not in [e.kind for e in earlier] and all(e.date < enacted_on for e in earlier)


def _awaiting_bill(number: str, deadline: str, day: dt.date) -> wc.BillDetail:
    ex = json.loads((publish.CONTRACTS_DIR / "examples" / "bill_awaiting.json").read_text())
    ex.update(bill_number=number, awaiting={"deadline": deadline, "deadline_date": day.isoformat()})
    return wc.BillDetail.model_validate(ex)


def test_governor_stage_bills_awaiting_a_week_past_the_deadline_are_listed():
    """Owner, 2026-12-23: a bill still awaiting the governor's action 7 days after the deadline
    is listed for a person to look up; other deadlines and fresher cases are not."""
    deadline = dt.date(2027, 3, 29)
    payloads = {
        "bills/HB3.json": _awaiting_bill("HB3", "governor", deadline),
        "bills/HB10.json": _awaiting_bill("HB10", "governor", deadline + dt.timedelta(days=1)),
        "bills/SB4.json": _awaiting_bill("SB4", "crossover", deadline - dt.timedelta(days=40)),
    }
    got = publish.overdue_records(payloads, deadline + dt.timedelta(days=7))
    assert [(o.bill_number, o.days_past) for o in got] == [("HB3", 7)]


def _bill(number: str, **over) -> wc.BillDetail:
    ex = json.loads((publish.CONTRACTS_DIR / "examples" / "bill_open.json").read_text())
    ex.update(bill_number=number, **over)
    return wc.BillDetail.model_validate(ex)


def test_the_digest_lists_stage_changes_big_moves_and_tomorrows_hearings_only():
    """D-15: a stage change on the forecast day, a move of 15 points or more, or a hearing the
    next day. A referral, a 14-point move or a hearing later in the week are not news, and
    neither is an action from the day before, which that day's digest listed (every bill here
    was forecast on Jan 19 and Jan 20)."""
    day, tomorrow = dt.date(2027, 1, 20), dt.date(2027, 1, 21)
    daily = [{"date": "2027-01-19", "p_law": 0.5}, {"date": "2027-01-20", "p_law": 0.5}]
    committee = {"name": "Courts of Justice", "chamber": "House"}
    ev = lambda kind, d=day: {"date": d.isoformat(), "kind": kind, "text": f"A {kind} action"}  # noqa: E731
    payloads = {
        "bills/HB1.json": _bill(
            "HB1",
            trajectory=daily,
            events=[ev("committee")],
            p_law_change_24h=0.02,
            next_hearing=None,
        ),
        "bills/HB2.json": _bill(
            "HB2",
            trajectory=daily,
            events=[ev("referred")],
            p_law_change_24h=-0.16,
            next_hearing=None,
        ),
        "bills/HB3.json": _bill(
            "HB3",
            trajectory=daily,
            events=[ev("committee", dt.date(2027, 1, 19))],
            p_law_change_24h=0.14,
            next_hearing={"date": tomorrow.isoformat(), "committee": committee},
        ),
        "bills/HB4.json": _bill(
            "HB4",
            trajectory=daily,
            events=[ev("referred")],
            p_law_change_24h=0.149,
            next_hearing={"date": "2027-01-23", "committee": committee},
        ),
        "bills/HB10.json": _bill(
            "HB10",
            trajectory=daily,
            events=[ev("referred"), ev("ended")],
            p_law_change_24h=None,
            next_hearing=None,
        ),
    }
    now = dt.datetime(2027, 1, 21, 2, tzinfo=dt.UTC)
    d = publish.digest_payload(payloads, day, tomorrow, now)
    got = {i.bill_number: i.reasons for i in d.items}
    assert got == {
        "HB1": ["stage_change"],
        "HB2": ["moved"],
        "HB3": ["hearing_tomorrow"],
        "HB10": ["stage_change"],
    }
    assert [i.bill_number for i in d.items] == ["HB1", "HB2", "HB3", "HB10"]
    assert d.items[0].event.text == "A committee action" and d.items[2].event is None
    assert publish.schema_name(f"digest/{day}.json") == "digest"
    publish.validators()["digest"].validate(json.loads(publish.serialize(d)))


def test_the_digest_keeps_actions_from_days_the_forecasts_were_held():
    """A bill last forecast on Jan 17 (Jan 18-19 held) gets its Jan 19 committee action in the
    Jan 20 digest; an action already in an earlier digest (Jan 17) does not come back."""
    day, tomorrow = dt.date(2027, 1, 20), dt.date(2027, 1, 21)
    ev = lambda d: {"date": d.isoformat(), "kind": "committee", "text": f"Action {d}"}  # noqa: E731
    traj = [{"date": "2027-01-17", "p_law": 0.4}, {"date": "2027-01-20", "p_law": 0.41}]
    payloads = {
        "bills/HB1.json": _bill(
            "HB1",
            events=[ev(dt.date(2027, 1, 17)), ev(dt.date(2027, 1, 19))],
            p_law_change_24h=0.01,
            next_hearing=None,
            trajectory=traj,
        ),
    }
    d = publish.digest_payload(payloads, day, tomorrow, dt.datetime(2027, 1, 21, 2, tzinfo=dt.UTC))
    assert [(i.bill_number, i.event.text) for i in d.items] == [("HB1", "Action 2027-01-19")]


def test_the_published_tree_carries_the_digest_of_its_forecast_day(payloads):
    digests = [k for k in payloads if k.startswith("digest/")]
    status: wc.Status = payloads["status.json"]  # type: ignore[assignment]
    assert digests == [f"digest/{status.data_through_date}.json"]


def test_every_calendar_date_of_every_session_has_a_site_label():
    """A date key without a label stopped the site build for 2025 in the session replay
    (D-67); a key added to the 2027 calendar later must not do the same."""
    import yaml

    from model import publish

    sessions = yaml.safe_load((publish.REPO_ROOT / "config" / "session_calendar.yaml").read_text())
    keys = {k for s in sessions["sessions"].values() for k in (s.get("dates") or {})}
    assert keys - set(publish.CALENDAR_LABELS) == set()
