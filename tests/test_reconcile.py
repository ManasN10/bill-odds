"""Reconciliation and totals (model/reconcile.py): a site that disagrees with its sources is
never published. Each deliberate mismatch below must stop the publish and leave the live tree
as it was."""

import datetime as dt
import json
from dataclasses import asdict

import pytest

from model import publish, reconcile
from model import web_contract as wc
from model.baselines import load_rates
from model.score_live import live_session_code, score_session


@pytest.fixture(scope="module")
def payloads(warehouse):
    session = live_session_code()
    as_of, scores = score_session(warehouse, session, load_rates())
    scored = {"model": "baseline2", "model_version": "baseline2-v0", "session_code": session,
              "as_of": as_of.isoformat(), "scores": [asdict(s) for s in scores]}  # fmt: skip
    now = dt.datetime(2026, 12, 21, tzinfo=dt.UTC)
    return publish.build_payloads(warehouse, scored, now, now)


def _publish(payloads, warehouse, target, snapshot=None):
    snap = snapshot if snapshot is not None else publish.snapshot_probabilities(payloads)
    publish.write_tree(payloads, target, check=lambda t: reconcile.check(t, warehouse, snap))


def _live_tree(tmp_path):
    """A target that already holds a 'last good' tree, to show a failure leaves it alone."""
    target = tmp_path / "data"
    target.mkdir()
    (target / "last_good.json").write_text("{}")
    return target


def test_a_tree_built_from_its_sources_reconciles(payloads, warehouse, tmp_path):
    target = tmp_path / "data"
    _publish(payloads, warehouse, target)
    meta = json.loads((target / "meta.json").read_text())
    assert (target / meta["download"]["path"]).exists()
    assert len(reconcile.site_probabilities(target)) > len(payloads)  # every place is checked


def test_a_changed_committee_rate_stops_the_publish(payloads, warehouse, tmp_path):
    rel = next(k for k, v in payloads.items()
               if k.startswith("committees/") and v.comparison is not None)  # fmt: skip
    c = payloads[rel]
    wrong = c.comparison.model_copy(
        update={"kill_rate": 0.5 if c.comparison.kill_rate != 0.5 else 0.4}
    )
    broken = {**payloads, rel: c.model_copy(update={"comparison": wrong})}
    target = _live_tree(tmp_path)
    with pytest.raises(reconcile.ReconciliationError, match=f"committee {c.id} .*kill_rate"):
        _publish(broken, warehouse, target)
    assert [p.name for p in target.iterdir()] == ["last_good.json"]  # the live tree is untouched


def test_a_changed_legislator_count_stops_the_publish(payloads, warehouse, tmp_path):
    rel = next(k for k, v in payloads.items() if k.startswith("legislators/") and v.seasons)
    m = payloads[rel]
    seasons = [m.seasons[0].model_copy(update={"n_bills": m.seasons[0].n_bills + 1}),
               *m.seasons[1:]]  # fmt: skip
    broken = {**payloads, rel: m.model_copy(update={"seasons": seasons})}
    with pytest.raises(reconcile.ReconciliationError, match=f"legislator {m.id} .*n_bills"):
        _publish(broken, warehouse, _live_tree(tmp_path))


def test_a_probability_that_differs_from_the_snapshot_stops_the_publish(
    payloads, warehouse, tmp_path
):
    index = payloads["bills/index.json"]
    bill = next(r for r in index.bills if r.p_law is not None)
    snapshot = publish.snapshot_probabilities(payloads)
    snapshot[bill.bill_number] = publish.fmt_p(bill.p_law + 0.000001)  # one millionth off
    target = _live_tree(tmp_path)
    with pytest.raises(
        reconcile.ReconciliationError, match=f"{bill.bill_number}: site .* != snapshot"
    ):
        _publish(payloads, warehouse, target, snapshot=snapshot)
    assert [p.name for p in target.iterdir()] == ["last_good.json"]


def test_site_totals_that_do_not_add_up_stop_the_publish(payloads, warehouse, tmp_path):
    meta = payloads["meta.json"]
    counts = meta.counts.model_copy(update={"open": meta.counts.open + 1})
    broken = {**payloads, "meta.json": meta.model_copy(update={"counts": counts})}
    with pytest.raises(reconcile.ReconciliationError, match="meta counts"):
        _publish(broken, warehouse, _live_tree(tmp_path))


def test_every_session_s_outcomes_add_up_to_its_in_scope_bills(warehouse):
    """enacted + failed + incorporated + continued + open = in-scope bills, per session."""
    rows = warehouse.execute(
        """SELECT b.session_code, count(*), count(o.terminal_class)
           FROM dim_bill AS b LEFT JOIN label_bill_outcome AS o USING (bill_key)
           WHERE b.is_in_scope GROUP BY 1"""
    ).fetchall()
    assert rows and all(n == m for _, n, m in rows)
    classes = {r[0] for r in warehouse.execute(
        "SELECT DISTINCT terminal_class FROM label_bill_outcome").fetchall()}  # fmt: skip
    assert classes <= {"enacted", "failed", "incorporated", "continued", "open"}


def test_the_download_matches_the_site_row_for_row(payloads, warehouse, tmp_path):
    target = tmp_path / "data"
    _publish(payloads, warehouse, target)
    meta = wc.Meta.model_validate_json((target / "meta.json").read_text())
    lines = (target / meta.download.path).read_text().splitlines()
    assert lines[0].split(",")[:2] == ["bill_number", "title"]
    assert len(lines) - 1 == meta.counts.bills == meta.download.rows


def test_a_scorecard_number_that_differs_from_the_reports_stops_the_publish(
    payloads, warehouse, tmp_path
):
    card = payloads["scorecard.json"]
    first = card.test.checkpoints[0]
    wrong = first.model_copy(update={"auc": first.auc + 0.01})
    test = card.test.model_copy(update={"checkpoints": [wrong, *card.test.checkpoints[1:]]})
    broken = {**payloads, "scorecard.json": card.model_copy(update={"test": test})}
    with pytest.raises(reconcile.ReconciliationError, match="scorecard test: differs"):
        _publish(broken, warehouse, _live_tree(tmp_path))


def test_a_changed_committee_record_on_a_bill_page_stops_the_publish(payloads, warehouse, tmp_path):
    rel = next(k for k, v in payloads.items()
               if k.startswith("bills/") and k != "bills/index.json"
               and getattr(v, "committee_record", None) is not None)  # fmt: skip
    b = payloads[rel]
    wrong = b.committee_record.model_copy(
        update={"n_bills_referred": b.committee_record.n_bills_referred + 1}
    )
    broken = {**payloads, rel: b.model_copy(update={"committee_record": wrong})}
    target = _live_tree(tmp_path)
    with pytest.raises(
        reconcile.ReconciliationError, match=f"bill {b.bill_number}: committee record"
    ):
        _publish(broken, warehouse, target)
    assert [p.name for p in target.iterdir()] == ["last_good.json"]


def test_stage_chances_that_do_not_multiply_to_p_law_stop_the_publish(
    payloads, warehouse, tmp_path
):
    rel = next(k for k, v in payloads.items()
               if k.startswith("bills/") and k != "bills/index.json"
               and getattr(v, "p_law", None) is not None)  # fmt: skip
    b = payloads[rel]
    # The baseline publishes no stage chances; give this bill four that miss p_law by a point.
    p = b.p_law + 0.01 if b.p_law < 0.98 else b.p_law - 0.01
    stages = wc.StageProbabilities(p1=p, p2=None, p3=None, p4=None)  # later stages cleared
    broken = {**payloads, rel: b.model_copy(update={"stage_probabilities": stages})}
    target = _live_tree(tmp_path)
    with pytest.raises(reconcile.ReconciliationError, match=f"bill {b.bill_number}: stage chances"):
        _publish(broken, warehouse, target)
    assert [p.name for p in target.iterdir()] == ["last_good.json"]


def test_a_bill_in_a_renamed_committee_reconciles(payloads, warehouse, tmp_path):
    """House "Labor and Commerce" is family "Commerce and Labor": committees.json lists the
    family name, the bill page the session's name. The 2025 replay stopped on exactly this
    (D-67); in 2027 it would hold every publish once a bill is referred there."""
    session = live_session_code()
    rec = publish.committee_records(warehouse, session)["H:Commerce and Labor"]
    rel = next(k for k, v in payloads.items()
               if k.startswith("bills/") and k != "bills/index.json"
               and getattr(v, "committee_record", None) is not None)  # fmt: skip
    b = payloads[rel]
    moved = b.model_copy(update={
        "committee": wc.Committee(name="Labor and Commerce", chamber="House"),
        "committee_record": rec,
    })  # fmt: skip
    _publish({**payloads, rel: moved}, warehouse, _live_tree(tmp_path))  # no error


def test_stage_chances_below_the_published_floor_reconcile_with_p_law_at_the_floor(
    payloads, warehouse, tmp_path
):
    """Three unlikely stages multiply to 0.0004; P(law) is published at the 0.005 floor. The
    2025 replay stopped on 393 such bills the day before crossover (D-67)."""
    target = tmp_path / "data"
    publish.write_tree(payloads, target, check=lambda t: None)
    page = next(
        p
        for p in sorted((target / "bills").glob("*.json"))
        if p.name != "index.json" and json.loads(p.read_text())["p_law"] is not None
    )
    b = json.loads(page.read_text())
    b["p_law"] = 0.005
    b["stage_probabilities"] = {"p1": 0.02, "p2": 0.2, "p3": 0.1, "p4": None}
    page.write_text(json.dumps(b))
    assert reconcile.bill_differences(target, warehouse) == []
    b["p_law"] = 0.006  # off the clipped product: still caught
    page.write_text(json.dumps(b))
    assert reconcile.bill_differences(target, warehouse) == [
        f"bill {b['bill_number']}: stage chances multiply to 0.005000, not p_law 0.006000"
    ]
