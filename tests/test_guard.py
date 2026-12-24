"""The publishing guard (D-60): a preview, candidate, baseline, rehearsal, synthetic or
override forecast can never publish through the live pipeline, and a request to publish without
a verified frozen model fails instead of quietly rehearsing."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from model import frozen
from pipeline import guard

V = "v1.0.0"


@pytest.fixture
def root(tmp_path) -> Path:
    folder = tmp_path / "frozen" / V
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text('{"model_version": "v1.0.0"}\n')
    return tmp_path / "frozen"


def good_run(root: Path) -> dict:
    return {
        "mode": "publish",
        "manifest": {
            "model_version": V,
            "publishable": True,
            "as_of_rule": {"override": False, "source": "history"},
            "frozen_manifest_sha256": frozen.sha256(root / V / "manifest.json"),
        },
    }


def tree(tmp_path: Path, *, model_version: str = V, preview=None) -> Path:
    t = tmp_path / "tree"
    (t / "bills").mkdir(parents=True, exist_ok=True)
    (t / "meta.json").write_text(json.dumps({"model_version": model_version, "preview": preview}))
    (t / "bills" / "index.json").write_text(json.dumps({"model_version": model_version}))
    return t


def test_a_frozen_model_forecast_by_the_rule_passes(root, tmp_path):
    guard.check(good_run(root), tree(tmp_path), version=V, root=root)


def test_option_b_forecasts_may_publish(root, tmp_path):
    run = good_run(root)
    run["manifest"]["as_of_rule"]["source"] = "bills"
    guard.check(run, tree(tmp_path), version=V, root=root)


@pytest.mark.parametrize(
    "model",
    [
        "candidate-2ac5968",
        "candidate-2ac5968-dirty",
        "baseline2",
        "rehearsal-2ac5968",
        "synthetic",
        "v1.0.1",
    ],
)
def test_any_other_model_is_refused(root, tmp_path, model):
    run = good_run(root)
    run["manifest"]["model_version"] = model
    with pytest.raises(guard.Refused, match="the run's model"):
        guard.check(run, tree(tmp_path), version=V, root=root)
    with pytest.raises(guard.Refused, match="web tree's model"):
        guard.check(good_run(root), tree(tmp_path, model_version=model), version=V, root=root)


def test_a_preview_tree_is_refused(root, tmp_path):
    t = tree(tmp_path, preview={"note": "Preview", "as_of": "2027-01-12"})
    with pytest.raises(guard.Refused, match="preview"):
        guard.check(good_run(root), t, version=V, root=root)


def test_an_override_or_a_rehearsal_is_refused(root, tmp_path):
    run = good_run(root)
    run["manifest"]["as_of_rule"] = {"override": True, "source": "override"}
    with pytest.raises(guard.Refused, match="not by the rule"):
        guard.check(run, tree(tmp_path), version=V, root=root)
    run = good_run(root) | {"mode": "rehearsal"}
    with pytest.raises(guard.Refused, match="rehearsal"):
        guard.check(run, tree(tmp_path), version=V, root=root)
    run = good_run(root)
    run["manifest"]["publishable"] = False
    with pytest.raises(guard.Refused, match="not publishable"):
        guard.check(run, tree(tmp_path), version=V, root=root)


def test_a_run_scored_with_another_frozen_manifest_is_refused(root, tmp_path):
    run = good_run(root)
    (root / V / "manifest.json").write_text('{"model_version": "v1.0.0", "edited": true}\n')
    with pytest.raises(guard.Refused, match="committed frozen model"):
        guard.check(run, tree(tmp_path), version=V, root=root)


def test_nothing_publishes_without_a_configured_version(root, tmp_path):
    with pytest.raises(guard.Refused, match="no frozen model version"):
        guard.check(good_run(root), tree(tmp_path), version=None, root=root)


def test_the_committed_config_names_no_model_before_the_freeze():
    """Until the owner freezes v1.0.0 and sets it, the pipeline can only rehearse."""
    assert guard.configured_version() is None


@pytest.mark.parametrize(
    "event, publish_input, live_var, expected",
    [
        ("workflow_dispatch", "false", "true", "rehearsal"),  # manual default: rehearsal
        ("schedule", "false", "false", "rehearsal"),  # schedule before go-live
        ("push", "true", "true", "rehearsal"),
    ],
)
def test_mode_is_rehearsal_unless_publishing_is_asked_for(event, publish_input, live_var, expected):
    assert (
        guard.decide_mode(event, publish_input, live_var, version=V, verify=lambda p: None)
        == expected
    )


def test_asking_to_publish_without_a_frozen_model_fails_loud(root):
    with pytest.raises(guard.Refused, match="names no frozen model"):
        guard.decide_mode("workflow_dispatch", "true", "false", version=None)

    def bad(path):
        raise frozen.FrozenError("chain.pkl does not match")

    with pytest.raises(guard.Refused, match="does not verify"):
        guard.decide_mode("schedule", "false", "true", version=V, verify=bad, root=root)
    assert (
        guard.decide_mode("schedule", "false", "true", version=V, verify=lambda p: None, root=root)
        == "publish"
    )


def test_a_run_whose_as_of_day_is_before_the_last_published_one_is_held(tmp_path):
    """The as-of day never moves backward (leakage audit 2026-12-23): such a run holds."""
    import datetime as dt

    from model import asof
    from pipeline import audit, score

    meta = {"model_version": "v1.0.0", "session_code": "20271", "as_of": "2027-02-09"}
    row = {
        "bill_key": "20271:HB1",
        "status": "open",
        "current_stage": 0,
        "p_law": 0.4,
        "p1": 0.5,
        "p2": None,
        "p3": None,
        "p4": None,
    }
    audit.write(tmp_path, [row], meta, dt.datetime(2027, 2, 10, 15, 17, tzinfo=dt.UTC))
    score.check_not_backward(dt.date(2027, 2, 9), tmp_path)  # same day: fine
    score.check_not_backward(dt.date(2027, 2, 10), tmp_path)  # later: fine
    with pytest.raises(asof.AsOfError, match="never moves backward"):
        score.check_not_backward(dt.date(2027, 2, 8), tmp_path)
    score.check_not_backward(dt.date(2027, 2, 8), tmp_path / "empty")  # no log yet: fine
