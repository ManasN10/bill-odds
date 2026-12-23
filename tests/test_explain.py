"""Explanations (D-55): groups, templates, and the leave-one-group-out effect."""

import datetime as dt
import re

import numpy as np
import polars as pl
import pytest

from model import calibrate as cal
from model import explain
from model import matrix as mx
from model.splits import Fold


@pytest.fixture(scope="module")
def templates():
    return explain.load_templates()


DAY = dt.date(2026, 12, 15)  # a row's snapshot_date: its sentences say "as of Dec 15"


def test_every_feature_and_design_column_has_one_explanation_group(templates):
    groups = templates["groups"]
    listed = [f for g in groups.values() for f in g["features"]]
    assert len(listed) == len(set(listed)), "a feature is in two groups"
    names = {f.name for f in mx.active_features(congestion=True)}
    assert names == set(listed)
    columns = ["committee_family=H:Rules", "last_vote_margin__missing", "current_stage=0",
               "patron_matches_governor_party*unified_government"]  # fmt: skip
    assert [explain.group_of(c, groups) for c in columns] == [
        "committee", "votes", "stage", "political_position"]  # fmt: skip


def test_templates_are_neutral(templates):
    """Invariant 7: no party names, colors or judgments in the sentences."""
    banned = re.compile(r"\b(democrat|republican|liberal|conservative|red|blue|good|bad|"
                        r"strong|weak|best|worst|should)\b", re.IGNORECASE)  # fmt: skip
    for name, g in templates["groups"].items():
        for key in ("up", "down", "fallback"):
            assert not banned.search(g[key]), (name, key, g[key])
    # The sentences written in Python, too.
    rows = [{"current_stage": st, "pending_in_money_committee": pm,
             "rereferred_to_money_committee": rr, "committee_backlog_as_of_d": b,
             "days_to_crossover": 5, "days_to_committee_deadline": 3, "snapshot_date": DAY}
            for st in (0, 2) for pm in (True, False) for rr in (True, False)
            for b in (None, 1, 40)]  # fmt: skip
    python_text = list(explain.SUBCOMMITTEE_TEXT.values()) + list(explain.STAGE_NAMES.values())
    python_text += [t for r in rows for t in (explain._money(r), explain._workload(r)) if t]
    for text in python_text:
        assert not banned.search(text), text


def test_a_missing_value_falls_back_to_the_neutral_sentence(templates):
    row = {"current_stage": 0, "committee_family": None, "committee_prior_kill_rate": None,
           "snapshot_date": DAY}  # fmt: skip
    assert explain.sentence("committee", "down", row, templates) == (
        "The committee that held it on Dec 15, and how that committee has handled bills "
        "before.")  # fmt: skip
    row = {"current_stage": 0, "committee_family": "H:Rules", "committee_prior_kill_rate": 0.78,
           "snapshot_date": DAY}  # fmt: skip
    assert explain.sentence("committee", "down", row, templates) == (
        "The committee that held it on Dec 15 (Rules) stopped about 78% of the bills referred to "
        "it in the two previous sessions.")  # fmt: skip


def _full_row(**overrides) -> dict:
    """A row with every value the templates print, so no sentence falls back."""
    row = {"snapshot_date": DAY, "current_stage": 1, "days_in_stage": 3,
           "committee_family": "H:Rules", "committee_prior_kill_rate": 0.2,
           "committee_backlog_as_of_d": 4, "days_to_crossover": 10,
           "days_to_committee_deadline": 20, "subcommittee_recommendation": "report",
           "pending_in_money_committee": False, "rereferred_to_money_committee": False,
           "last_vote_margin": 0.6, "events_last_7d": 2, "is_prefiled": True,
           "days_since_introduction": 30, "is_senate_bill": False,
           "patron_prior_pass_rate": 0.4, "patron_is_majority": True,
           "patron_matches_governor_party": True}  # fmt: skip
    return row | overrides


def test_every_sentence_that_depends_on_the_day_names_the_day(templates):
    """A forecast is read after the day its features describe, so a sentence about where the
    bill stands says which day ("as of Dec 15"); facts fixed for the session carry no date.
    Every group says which kind it is, and every sentence, filled or fallback, follows it."""
    for name, g in templates["groups"].items():
        assert isinstance(g.get("dated"), bool), f"{name}: say dated: true or false"
        # filled at every stage, then the fallback
        rows = [_full_row(current_stage=s) for s in explain.STAGE_NAMES]
        rows.append({"snapshot_date": DAY, "current_stage": 0})
        for row in rows:
            for direction in ("up", "down"):
                text = explain.sentence(name, direction, row, templates)
                assert ("Dec 15" in text) == g["dated"], (name, direction, text)
                assert not re.search(r"\b(yet|ago|now|currently|at the moment|past week|"
                                     r"so far|today)\b", text, re.IGNORECASE), text  # fmt: skip
    # the sentences written in Python, with every value they can take
    for value in explain.SUBCOMMITTEE_TEXT:
        row = _full_row(subcommittee_recommendation=value)
        assert "Dec 15" in explain.sentence("subcommittee", "up", row, templates), value
    for pm, rr in ((True, True), (False, True), (False, False)):
        row = _full_row(pending_in_money_committee=pm, rereferred_to_money_committee=rr)
        assert "Dec 15" in explain._money(row)
    for backlog in (None, 1, 40):
        assert "Dec 15" in explain._workload(_full_row(committee_backlog_as_of_d=backlog))
    assert explain.as_of_text({"snapshot_date": "2025-03-02"}) == "Mar 2"


def test_committee_workload_is_its_own_group_and_states_the_bills_values(templates):
    """A push from a busy committee is explained by its workload, not by its kill rate."""
    groups = templates["groups"]
    assert explain.group_of("committee_congestion", groups) == "committee_workload"
    assert explain.group_of("committee_backlog_as_of_d", groups) == "committee_workload"
    row = {"current_stage": 0, "committee_backlog_as_of_d": 45, "days_to_crossover": 12,
           "snapshot_date": DAY}  # fmt: skip
    assert explain.sentence("committee_workload", "down", row, templates) == (
        "As of Dec 15, its committee has 45 bills open, including this one, with 12 days left "
        "before crossover.")  # fmt: skip
    row = {"current_stage": 2, "committee_backlog_as_of_d": 1, "days_to_committee_deadline": 0,
           "snapshot_date": DAY}  # fmt: skip
    assert explain.sentence("committee_workload", "up", row, templates) == (
        "As of Dec 15, its committee has 1 bill open, including this one.")  # fmt: skip
    row = {"current_stage": 1, "committee_backlog_as_of_d": None,
           "snapshot_date": DAY}  # between committees  # fmt: skip
    assert explain.sentence("committee_workload", "up", row, templates) == (
        "As of Dec 15, it is not in a committee.")  # fmt: skip


class _FakeModel:
    """A stage model whose log-odds is a fixed sum of two columns' contributions."""

    def __init__(self, contrib):
        self.contrib = np.asarray(contrib, dtype=float)

    def predict(self, rows):
        return cal.sigmoid(self.contrib.sum(axis=1))

    def logit_contributions(self, rows):
        return self.contrib, ["committee_family=H:Rules", "is_prefiled"]


def test_leaving_a_group_out_removes_exactly_its_push(templates):
    groups = templates["groups"]
    rows = pl.DataFrame({"current_stage": [0, 0]})
    chain = explain.Chain(
        Fold(2025, (2024,), "LIS"),
        {
            1: {
                "choice": "linear",
                "models": {"linear": _FakeModel([[1.0, 0.5], [-1.0, 0.0]])},
                "cal": cal.Calibrator("none"),
            }
        },  # fmt: skip
        cal.Calibrator("none"),
    )
    p, deltas = explain.effects(chain, rows, groups)
    names = list(groups)
    committee, intro = names.index("committee"), names.index("introduction")
    assert p[0] == pytest.approx(cal.sigmoid(1.5))
    assert deltas[0, committee] == pytest.approx(cal.sigmoid(1.5) - cal.sigmoid(0.5))
    assert deltas[0, intro] == pytest.approx(cal.sigmoid(1.5) - cal.sigmoid(1.0))
    assert deltas[1, intro] == 0.0  # no push, no effect


def test_every_subcommittee_value_has_a_sentence(templates):
    for value in ("none", "report", "table", "pbi", "continue", "other"):
        row = {"current_stage": 0, "subcommittee_recommendation": value, "snapshot_date": DAY}
        text = explain.sentence("subcommittee", "up", row, templates)
        fallback = templates["groups"]["subcommittee"]["fallback"].format(as_of="Dec 15")
        assert text != fallback, value


def test_the_money_committee_sentence_follows_the_bill_not_the_effect(templates):
    in_money = {"current_stage": 0, "pending_in_money_committee": True,
                "rereferred_to_money_committee": True, "snapshot_date": DAY}  # fmt: skip
    out = {"current_stage": 0, "pending_in_money_committee": False,
           "rereferred_to_money_committee": False, "snapshot_date": DAY}  # fmt: skip
    for direction in ("up", "down"):
        assert "is in a money committee" in explain.sentence(
            "money_committee", direction, in_money, templates)  # fmt: skip
        assert explain.sentence("money_committee", direction, out, templates) == (
            "As of Dec 15, it is not in a money committee.")  # fmt: skip


def test_a_bill_at_the_published_bound_still_shows_its_factors(templates):
    groups = templates["groups"]
    rows = pl.DataFrame({"current_stage": [0]})
    chain = explain.Chain(
        Fold(2025, (2024,), "LIS"),
        {
            1: {
                "choice": "linear",
                "models": {"linear": _FakeModel([[6.0, 2.0]])},
                "cal": cal.Calibrator("none"),
            }
        },  # fmt: skip
        cal.Calibrator("none"),
    )
    p, deltas = explain.effects(chain, rows, groups)
    assert p[0] == pytest.approx(cal.CLIP[1])  # shown clipped
    assert deltas[0, list(groups).index("committee")] > 0.01  # but the push is still measured


def test_forecasts_at_the_clip_print_as_bounds():
    assert explain.display_pct(0.005) == "under 1%"
    assert explain.display_pct(0.995) == "over 99%"
    assert explain.display_pct(0.424) == "42%"
