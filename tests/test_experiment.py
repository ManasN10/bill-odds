"""The A/B test's statistics (model/experiment.py) on simulated visitors: a known effect is
shipped, no effect is not, and a broken split voids the result whatever it shows."""

from __future__ import annotations

import datetime as dt

import numpy as np
import polars as pl
import pytest

from model import experiment as ex


def simulate(
    n_control: int, n_test: int, p_control: float, p_test: float, seed: int
) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    variant = ["control"] * n_control + ["test"] * n_test
    p = np.array([p_control] * n_control + [p_test] * n_test)
    submitted = rng.random(len(p)) < p
    return pl.DataFrame(
        {
            "visitor_id": [f"v{i}" for i in range(len(p))],
            "variant": variant,
            "exposed": True,
            "submitted": submitted,
            "confirmed": submitted & (rng.random(len(p)) < 0.6),
            "why_viewed": rng.random(len(p)) < 0.5,
            "bounced_10s": rng.random(len(p)) < 0.3,
            "internal": False,
            "is_bot": False,
        }
    )


def test_the_power_table_is_recomputed_and_matches_the_plan():
    """D-14 quotes about 1,470 per arm for 5% -> 7.5%, and 11.2%, 9.6%, 8.1% at 300, 500, 1,000."""
    assert ex.n_per_arm(0.05, 0.075) == 1471
    assert [round(100 * ex.mde(n), 1) for n in (300, 500, 1000)] == [11.2, 9.6, 8.1]
    assert ex.mde(ex.n_per_arm(0.05, 0.075)) == pytest.approx(0.075, abs=2e-4)


def test_a_known_effect_is_shipped():
    r = ex.readout(simulate(4000, 4000, 0.05, 0.08, seed=1))
    assert r["decision"] == "ship test"
    assert r["posterior"]["p_b_better"] > 0.999
    lo, hi = r["posterior"]["diff_ci95"]
    assert lo < 0.03 < hi  # the true difference is inside the 95% interval


def null_ship_rate(n_sims: int = 1000, n: int = 1000, p: float = 0.05) -> float:
    """How often the rule ships the test when both arms truly convert at p."""
    rng = np.random.default_rng(7)
    conv = rng.binomial(n, p, size=(n_sims, 2))
    shipped = 0
    for s, (a, b) in enumerate(conv):
        post = ex.posterior(int(a), n, int(b), n, draws=20_000, seed=s)
        shipped += ex.decide(ex.srm(n, n), post) == "ship test"
    return shipped / n_sims


def test_no_effect_is_shipped_about_one_time_in_twenty():
    """P(B > A) >= 95% is a one-sided 5% error rate when there is no effect; at 1,000 visitors
    per arm the 0.5-point loss limit barely binds, so about 5% of null tests ship. Measured
    over 1,000 simulated null experiments (standard error about 0.7 points)."""
    rate = null_ship_rate()
    assert 0.03 <= rate <= 0.07, rate
    assert ex.readout(simulate(1000, 1000, 0.05, 0.05, seed=3))["decision"] == "inconclusive"


def test_a_broken_split_voids_the_result_even_with_an_effect():
    r = ex.readout(simulate(1200, 800, 0.05, 0.10, seed=4))
    assert r["srm"]["mismatch"] and r["srm"]["p"] < 1e-6
    assert r["decision"] == "invalid: sample ratio mismatch"
    assert not ex.srm(1010, 990)["mismatch"]  # ordinary noise is not a mismatch


def test_internal_devices_and_bots_are_excluded_before_anything_is_counted():
    v = simulate(500, 500, 0.05, 0.05, seed=5).with_columns(
        pl.Series("internal", [i < 20 for i in range(1000)]),
        pl.Series("is_bot", [i >= 990 for i in range(1000)]),
    )
    r = ex.readout(v)
    assert (
        r["n_excluded"] == 30 and r["arms"]["control"]["n"] == 480 and r["arms"]["test"]["n"] == 490
    )


def test_visitors_are_built_from_the_event_export():
    t = dt.datetime(2027, 1, 20, 12)

    def ev(i, who, event, **p):
        return {
            "distinct_id": who,
            "event": event,
            "timestamp": t + dt.timedelta(seconds=i),
            "$feature_flag": p.get("flag"),
            "$feature_flag_response": p.get("resp"),
            "internal": p.get("internal"),
            "is_bot": None,
        }

    events = pl.DataFrame(
        [
            ev(0, "a", "$pageview"),
            ev(1, "a", "$feature_flag_called", flag=ex.EXPERIMENT_KEY, resp="test"),
            ev(2, "a", "bill_dwell_10s"),
            ev(3, "a", "follow_form_submitted"),
            ev(4, "a", "follow_confirmed"),
            ev(0, "b", "$pageview"),
            ev(1, "b", "$feature_flag_called", flag=ex.EXPERIMENT_KEY, resp="control"),
            ev(0, "c", "$pageview"),  # never exposed: not in the experiment
            ev(
                0,
                "d",
                "$feature_flag_called",
                flag=ex.EXPERIMENT_KEY,
                resp="control",
                internal=True,
            ),
        ]
    )
    v = ex.from_events(events).sort("visitor_id")
    assert v["visitor_id"].to_list() == ["a", "b", "d"]
    assert v.row(0, named=True) | {} == {
        "visitor_id": "a",
        "variant": "test",
        "exposed": True,
        "submitted": True,
        "confirmed": True,
        "why_viewed": False,
        "bounced_10s": False,
        "internal": False,
        "is_bot": False,
    }
    assert v.row(1, named=True)["bounced_10s"] is True
    assert ex.readout(v)["n_excluded"] == 1
    md = ex.render(ex.readout(v))
    assert md.startswith("# Readout: exp-why-card-position-v1") and "Split check" in md
    # an export without the optional is_bot column (PostHog drops known bots in the browser)
    # reads the same
    assert ex.from_events(events.drop("is_bot")).sort("visitor_id").equals(v)


def test_a_visitor_in_both_variants_stops_the_readout():
    t = dt.datetime(2027, 1, 20)
    events = pl.DataFrame(
        [
            {
                "distinct_id": "a",
                "event": "$feature_flag_called",
                "timestamp": t,
                "$feature_flag": ex.EXPERIMENT_KEY,
                "$feature_flag_response": r,
                "internal": None,
                "is_bot": None,
            }
            for r in ("test", "control")
        ]
    )
    with pytest.raises(ValueError, match="both variants"):
        ex.from_events(events)
