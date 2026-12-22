"""The model matrix and the stage models (D-54, D-55)."""

from datetime import date, timedelta

import numpy as np
import polars as pl
import pytest

from model import matrix as mx
from model import train


@pytest.fixture(scope="module")
def lightgbm():
    """LightGBM needs the OpenMP runtime. Where it cannot load (macOS without libomp), these
    tests skip with the reason, as the warehouse tests do without a warehouse."""
    try:
        return train._import_lightgbm()
    except RuntimeError as e:
        pytest.skip(str(e))


def _bill_days(key: str, year: int, stages: list[int], final_stage: int) -> list[dict]:
    start = date(year, 1, 10)
    return [
        {"bill_key": key, "session_year": year, "snapshot_date": start + timedelta(days=i),
         "current_stage": s, "final_stage": final_stage}
        for i, s in enumerate(stages)
    ]  # fmt: skip


def test_stage_model_rows_are_rows_below_j_whose_bill_reached_the_previous_milestone():
    rows = (
        _bill_days("A", 2020, [0, 0, 1, 2], final_stage=4)  # enacted
        + _bill_days("B", 2020, [0, 0, 0], final_stage=0)  # died in committee
        + _bill_days("C", 2020, [0, 1, 1], final_stage=1)  # cleared committee, then died
    )
    frame = pl.DataFrame(rows)
    p1 = mx.stage_rows(frame, 1)
    assert p1.group_by("bill_key").agg(pl.len(), pl.col("y").first()).sort("bill_key").rows() == [
        ("A", 2, 1), ("B", 3, 0), ("C", 1, 1),
    ]  # fmt: skip
    # P2 learns from every row below stage 2 of bills that reached M1, stage-0 days included,
    # so it can be applied to a bill still in committee.
    p2 = mx.stage_rows(frame, 2)
    assert p2.group_by("bill_key").agg(pl.len(), pl.col("y").first()).sort("bill_key").rows() == [
        ("A", 3, 1), ("C", 3, 0),
    ]  # fmt: skip


def test_recency_weights_halve_every_half_life_and_infinity_weighs_all_equally():
    years = pl.Series([2024, 2023, 2022, 2020])
    assert mx.recency_weights(years, 2025, 1.0).tolist() == [1.0, 0.5, 0.25, 0.0625]
    assert mx.recency_weights(years, 2025, 2.0)[1] == pytest.approx(0.5**0.5)
    assert mx.recency_weights(years, 2025, None).tolist() == [1.0] * 4
    with pytest.raises(ValueError):
        mx.recency_weights(pl.Series([2025]), 2025, 1.0)


def test_row_weight_unchanged_when_future_rows_removed():
    """D-54: a row's weight may not depend on the bill's future (such as how many more days it
    will spend at its stage, or how many rows it has). Cutting every bill's rows after day t
    leaves each remaining row's weight as it was, through the one weight function every fit
    uses."""
    frame = pl.DataFrame(
        _bill_days("A", 2022, [0] * 30 + [1] * 5, final_stage=1)
        + _bill_days("B", 2022, [0] * 8, final_stage=0)
        + _bill_days("C", 2024, [0] * 50, final_stage=2)
    )
    rows = mx.stage_rows(frame, 1)
    keyed = rows.select("bill_key", "snapshot_date").with_columns(
        pl.Series("w", mx.row_weights(rows, 2025, 2.0)))  # fmt: skip
    cut = rows.sort("bill_key", "snapshot_date").filter(
        pl.int_range(pl.len()).over("bill_key") < 5)  # each bill's first five days  # fmt: skip
    again = cut.select("bill_key", "snapshot_date").with_columns(
        pl.Series("w", mx.row_weights(cut, 2025, 2.0)))  # fmt: skip
    joined = again.join(keyed, on=["bill_key", "snapshot_date"], suffix="_full")
    assert joined.height == cut.height > 0
    assert joined["w"].to_list() == joined["w_full"].to_list()
    by_session = keyed.join(rows.select("bill_key", "snapshot_date", "session_year"),
                            on=["bill_key", "snapshot_date"])  # fmt: skip
    assert by_session.group_by("session_year").agg(pl.col("w").n_unique())["w"].max() == 1


def test_congestion_uses_the_deadline_of_the_bills_chamber():
    frame = pl.DataFrame({
        "current_stage": [0, 2, 0, 1],
        "committee_backlog_as_of_d": [30, 30, None, 10],
        "days_to_crossover": [10, -5, 3, 0],
        "days_to_committee_deadline": [20, 15, 9, -2],
    })  # fmt: skip
    out = mx.add_congestion(frame)[mx.CONGESTION].to_list()
    # origin chamber: crossover; second chamber: committee deadline; at least one day left
    assert out == [3.0, 2.0, None, 10.0]


def _toy_training(n_bills: int = 400, seed: int = 0) -> pl.DataFrame:
    """Bills whose chance of clearing committee rises with a numeric signal and differs by a
    category; every active feature is present so the real encoders can run."""
    rng = np.random.default_rng(seed)
    feats = mx.active_features()
    rows = []
    for b in range(n_bills):
        year = 2016 + b % 4
        signal = rng.normal()
        party = "D" if b % 2 else "R"
        reached = int(rng.random() < 1 / (1 + np.exp(-(2 * signal + (party == "D")))))
        for d in range(3):
            row = {f.name: (0 if f.kind != "category" else None) for f in feats}
            row |= {"bill_key": f"{year}:HB{b}", "session_year": year,
                    "snapshot_date": date(year, 1, 10 + d), "current_stage": 0,
                    "final_stage": reached, "patron_prior_pass_rate": signal,
                    "patron_party": party, "phase": "session",
                    "patron_is_majority": bool(b % 3), "unified_government": year == 2016,
                    "patron_matches_governor_party": bool(b % 5)}  # fmt: skip
            rows.append(row)
    frame = pl.DataFrame(rows, infer_schema_length=None)
    bools = [f.name for f in feats if f.kind == "bool"]
    return frame.with_columns(pl.col(bools).cast(pl.Boolean))


def test_linear_encoder_is_fitted_on_training_rows_only():
    train_rows = _toy_training()
    enc = mx.LinearEncoder(mx.active_features()).fit(train_rows)
    x = enc.transform(train_rows)
    assert np.allclose(x.mean(axis=0), 0, atol=1e-9)
    new = train_rows.head(2).with_columns(pl.lit("X").alias("patron_party"))
    cols = enc.columns
    unseen = enc.transform(new)[:, cols.index("patron_party=other")]
    seen = enc.transform(train_rows.head(2))[:, cols.index("patron_party=other")]
    assert (unseen > seen).all()  # an unseen party goes to "other", not to a known level


def test_linear_stage_model_learns_the_signal_and_is_deterministic():
    rows = _toy_training()
    cfg = train.LinearConfig(C=1.0, half_life=2.0)
    a = train.fit_stage(rows, 1, cfg, 2020, mx.active_features())
    b = train.fit_stage(rows, 1, cfg, 2020, mx.active_features())
    p = a.predict(rows)
    assert np.array_equal(p, b.predict(rows))
    signal = rows["patron_prior_pass_rate"].to_numpy()
    assert p[signal > 1].mean() > 0.7 > 0.3 > p[signal < -1].mean()


def test_contributions_add_up_to_the_log_odds(lightgbm):
    rows = _toy_training()
    for cfg in (train.LinearConfig(), train.TreeConfig(min_data_in_leaf=20, num_leaves=7)):
        model = train.fit_stage(rows, 1, cfg, 2020, mx.active_features())
        contrib, names = model.logit_contributions(rows)
        p = model.predict(rows)
        logit = np.log(p / (1 - p))
        # the contributions explain each row's log-odds up to one constant (the base value)
        base = logit - contrib.sum(axis=1)
        assert np.allclose(base, base[0], atol=1e-6)
        assert len(names) == contrib.shape[1]


def test_tree_stage_model_stops_early_on_the_last_training_session_and_is_deterministic(
    lightgbm,
):
    rows = _toy_training()
    cfg = train.TreeConfig(min_data_in_leaf=20, num_leaves=7, learning_rate=0.1)
    a = train.fit_stage(rows, 1, cfg, 2020, mx.active_features())
    b = train.fit_stage(rows, 1, cfg, 2020, mx.active_features())
    assert a.n_trees == b.n_trees and a.n_trees < cfg.max_rounds
    assert np.array_equal(a.predict(rows), b.predict(rows))


def test_tree_search_draws_at_most_forty_fixed_configurations():
    assert train.tree_sample(5, 2.0) == train.tree_sample(5, 2.0)
    assert len({train.config_id(c) for c in train.tree_sample(40, None)}) == 40
    with pytest.raises(ValueError):
        train.tree_sample(41, None)


def test_encoders_ignore_label_columns():
    """Invariant 1: shuffling the outcome columns leaves every design matrix unchanged."""
    rng = np.random.default_rng(5)
    n = 200
    frame = pl.DataFrame({
        "x_num": rng.normal(size=n), "x_cat": rng.choice(["a", "b"], n),
        "enacted": rng.integers(0, 2, n), "final_stage": rng.integers(0, 5, n),
        "policy_enacted": rng.integers(0, 2, n), "terminal_class": rng.choice(["x", "y"], n),
    })  # fmt: skip
    features = [mx.Feature("x_num", "number"), mx.Feature("x_cat", "category")]
    shuffled = frame.with_columns(
        pl.col(c).shuffle(seed=1) for c in ("enacted", "final_stage", "policy_enacted",
                                            "terminal_class")
    )  # fmt: skip
    encoders = (lambda: mx.LinearEncoder(features, interactions=()),
                lambda: mx.TreeEncoder(features))  # fmt: skip
    for make in encoders:
        a = make().fit(frame).transform(frame)
        b = make().fit(shuffled).transform(shuffled)
        assert np.array_equal(a, b, equal_nan=True)


def test_no_label_or_key_column_is_an_active_feature():
    names = {f.name for f in mx.active_features(congestion=True)}
    assert not names & set(mx.NOT_FEATURES)


def test_cached_results_are_refused_after_the_data_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(train, "FINGERPRINT", tmp_path / "fingerprint.json")
    monkeypatch.setattr(train, "_checked", {})
    frame = pl.DataFrame(_bill_days("A", 2022, [0, 0, 1], final_stage=1))
    train.check_cache(frame)  # records the fingerprint
    train.check_cache(frame.clone())  # same data: fine
    changed = frame.with_columns(pl.lit(2).alias("final_stage"))
    with pytest.raises(RuntimeError, match="other data"):
        train.check_cache(changed)


def test_joining_bill_attributes_does_not_invalidate_the_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(train, "FINGERPRINT", tmp_path / "fingerprint.json")
    monkeypatch.setattr(train, "_checked", {})
    frame = pl.DataFrame(_bill_days("A", 2022, [0, 0, 1], final_stage=1))
    train.check_cache(frame)
    train.check_cache(frame.with_columns(pl.lit("A").alias("cluster"),
                                         pl.lit(False).alias("is_carryover")))  # fmt: skip


def test_every_stage_takes_the_blend_only_when_it_beats_both_models():
    """D-08 as amended: P4 follows the P1-P3 rule, so the governor stage is not special."""
    assert train.choose({"linear": 0.1814, "tree": 0.1831, "blend": 0.1767}) == "blend"
    assert train.choose({"linear": 0.1814, "tree": 0.1831, "blend": 0.1820}) == "linear"
    assert train.choose({"linear": 0.1900, "tree": 0.1831, "blend": 0.1850}) == "tree"
    assert train.choose({"linear": 0.18, "tree": 0.19, "blend": 0.18}) == "linear"  # a tie
    assert train.choose({"linear": 0.19, "tree": 0.18, "blend": 0.18}) == "tree"


def test_an_optional_feature_is_kept_only_for_a_gain_of_at_least_0_0005():
    assert train.MIN_OPTIONAL_GAIN == 0.0005
    assert not train.keep_optional(0.18139, 0.18138)  # P4's old 0.00001 gain no longer counts
    assert train.keep_optional(0.2920, 0.2901)
    assert train.keep_optional(0.5000, 0.4994)
    assert not train.keep_optional(0.5000, 0.4996)  # just under the minimum
    assert not train.keep_optional(0.5000, 0.5010)
