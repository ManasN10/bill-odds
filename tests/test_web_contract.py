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
    "bills_index": "bills_index",
    "meta": "meta",
    "status": "status",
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


def test_every_in_scope_live_bill_gets_a_valid_page(payloads, warehouse):
    n = warehouse.execute(
        "SELECT count(*) FROM dim_bill WHERE session_code = ? AND is_in_scope",
        [live_session_code()],
    ).fetchone()[0]
    index = payloads["bills/index.json"]
    assert len(index.bills) == n == sum(k.startswith("bills/") for k in payloads) - 1
    checks = publish.validators()
    for rel, model in payloads.items():
        checks[publish.schema_name(rel)].validate(json.loads(publish.serialize(model)))


def test_resolved_bills_show_an_outcome_and_open_bills_a_probability(payloads):
    for model in payloads.values():
        if not isinstance(model, wc.BillDetail):
            continue
        if model.status == "open":
            assert model.p_law is not None and model.outcome is None and model.trajectory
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
