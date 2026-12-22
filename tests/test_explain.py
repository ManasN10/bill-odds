"""Explanations (D-55): groups, templates, and the leave-one-group-out effect."""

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
             "days_to_crossover": 5, "days_to_committee_deadline": 3}
            for st in (0, 2) for pm in (True, False) for rr in (True, False)
            for b in (None, 1, 40)]  # fmt: skip
    python_text = list(explain.SUBCOMMITTEE_TEXT.values()) + list(explain.STAGE_NAMES.values())
    python_text += [t for r in rows for t in (explain._money(r), explain._workload(r)) if t]
    for text in python_text:
        assert not banned.search(text), text


def test_a_missing_value_falls_back_to_the_neutral_sentence(templates):
    row = {"current_stage": 0, "committee_family": None, "committee_prior_kill_rate": None}
    assert explain.sentence("committee", "down", row, templates) == (
        templates["groups"]["committee"]["fallback"])  # fmt: skip
    row = {"current_stage": 0, "committee_family": "H:Rules", "committee_prior_kill_rate": 0.78}
    assert explain.sentence("committee", "down", row, templates) == (
        "Its committee (Rules) stopped about 78% of the bills referred to it in the two previous "
        "sessions.")  # fmt: skip


def test_committee_workload_is_its_own_group_and_states_the_bills_values(templates):
    """A push from a busy committee is explained by its workload, not by its kill rate."""
    groups = templates["groups"]
    assert explain.group_of("committee_congestion", groups) == "committee_workload"
    assert explain.group_of("committee_backlog_as_of_d", groups) == "committee_workload"
    row = {"current_stage": 0, "committee_backlog_as_of_d": 45, "days_to_crossover": 12}
    assert explain.sentence("committee_workload", "down", row, templates) == (
        "Its committee has 45 bills open, including this one, with 12 days left before "
        "crossover.")  # fmt: skip
    row = {"current_stage": 2, "committee_backlog_as_of_d": 1, "days_to_committee_deadline": 0}
    assert explain.sentence("committee_workload", "up", row, templates) == (
        "Its committee has 1 bill open, including this one.")  # fmt: skip
    row = {"current_stage": 1, "committee_backlog_as_of_d": None}  # between committees
    assert explain.sentence("committee_workload", "up", row, templates) == (
        "It is not in a committee at the moment.")  # fmt: skip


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
        row = {"current_stage": 0, "subcommittee_recommendation": value}
        text = explain.sentence("subcommittee", "up", row, templates)
        assert text != templates["groups"]["subcommittee"]["fallback"], value


def test_the_money_committee_sentence_follows_the_bill_not_the_effect(templates):
    in_money = {"current_stage": 0, "pending_in_money_committee": True,
                "rereferred_to_money_committee": True}  # fmt: skip
    out = {"current_stage": 0, "pending_in_money_committee": False,
           "rereferred_to_money_committee": False}  # fmt: skip
    for direction in ("up", "down"):
        assert "is in a money committee" in explain.sentence(
            "money_committee", direction, in_money, templates)  # fmt: skip
        assert explain.sentence("money_committee", direction, out, templates) == (
            "It is not in a money committee.")  # fmt: skip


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
