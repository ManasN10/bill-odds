"""Backtest evaluation (D-55): the headline product, rolling calibration, paired scores."""

import json
from datetime import date

import numpy as np
import polars as pl
import pytest

from model import evaluate as ev


def test_the_headline_multiplies_only_the_stages_above_the_bills_stage():
    frame = pl.DataFrame({
        "bill_key": ["A", "B"], "snapshot_date": [date(2025, 2, 1)] * 2, "current_stage": [0, 2],
    })  # fmt: skip
    stage = pl.DataFrame({
        "fold": [2025] * 6,
        "bill_key": ["A", "A", "A", "A", "B", "B"],
        "snapshot_date": [date(2025, 2, 1)] * 6,
        "stage": [1, 2, 3, 4, 3, 4],
        "p": [0.5, 0.8, 0.9, 0.95, 0.7, 0.9],
    })  # fmt: skip
    out = ev.headline(stage, frame, "p").sort("bill_key")
    assert out["p_headline"].to_list() == pytest.approx([0.5 * 0.8 * 0.9 * 0.95, 0.7 * 0.9])


def test_rolling_calibration_fits_on_earlier_folds_only():
    rng = np.random.default_rng(0)
    folds = np.repeat([2019, 2020, 2021], 2000)
    p = rng.uniform(0.05, 0.95, folds.size)
    y = (rng.random(folds.size) < p).astype(float)
    out = ev._rolling_fit_apply("platt", folds, p, y, np.ones(folds.size, bool))
    y2 = y.copy()
    y2[folds == 2021] = 1 - y2[folds == 2021]
    again = ev._rolling_fit_apply("platt", folds, p, y2, np.ones(folds.size, bool))
    assert np.array_equal(out[folds == 2021], again[folds == 2021])
    assert not np.array_equal(out[folds == 2020], out[folds == 2021][:2000])


def test_a_fixed_rerun_keeps_the_stored_calibrators_and_chooses_nothing():
    """`--backtest --fixed-config` (D-57): on rebuilt data the calibrator is the stored one,
    even when another would now score better; the scores are still reported."""
    rng = np.random.default_rng(1)
    n = 3000
    folds = np.repeat([2019, 2020, 2021], n)
    # forecasts squeezed toward 0.5, so a calibrator would help and a free choice is not `none`
    truth = rng.uniform(0.02, 0.98, folds.size)
    y = (rng.random(folds.size) < truth).astype(float)
    rows = pl.DataFrame({
        "fold": folds, "bill_key": [f"b{i}" for i in range(folds.size)],
        "snapshot_date": [date(2021, 1, 1)] * folds.size,
        "p_headline": 0.5 + 0.2 * (truth - 0.5), "enacted": y,
        **{f"is_{c}": [True] * folds.size for c in ev.CHECKPOINTS},
    })  # fmt: skip
    free_p, free = ev.calibrate_headline(rows)
    assert free["choice"] != "none"
    fixed_p, fixed = ev.calibrate_headline(rows, kind="none")
    assert fixed["choice"] == "none" and np.array_equal(fixed_p, rows["p_headline"].to_numpy())
    assert fixed["mean_log_loss_2020_2025"] == free["mean_log_loss_2020_2025"]
    stage = pl.DataFrame({
        "stage": np.repeat([1, 2, 3, 4], folds.size), "fold": np.tile(folds, 4),
        "bill_key": [f"b{i}" for i in range(folds.size)] * 4,
        "snapshot_date": [date(2021, 1, 1)] * (4 * folds.size),
        "p": np.tile(0.5 + 0.2 * (truth - 0.5), 4),
        "final_stage": np.tile(np.where(y > 0, 4, 0), 4),
    })  # fmt: skip
    _, chosen = ev.calibrate_stages(stage, kinds={str(j): "none" for j in (1, 2, 3, 4)})
    assert {c["choice"] for c in chosen.values()} == {"none"}


def test_checkpoint_scores_compare_every_model_on_the_same_bills():
    rng = np.random.default_rng(1)
    n = 300
    y = (rng.random(n) < 0.4).astype(int)
    table = pl.DataFrame({"bill_key": [f"B{i}" for i in range(n)], "enacted": y})
    for m in ev.MODELS:
        noise = rng.uniform(0.2, 0.6, n) if m != "staged" else np.where(y == 1, 0.7, 0.2)
        table = table.with_columns(pl.Series(f"p_{m}", noise))
    score, reps = ev.score_checkpoint(table, seed=3)
    assert score["n_bills"] == score["n_rows"] == n
    b3 = score["models"]["B3"]
    assert b3["bss_B3"] == 0 and b3["brier_minus_B3_ci"] == [0.0, 0.0]
    staged = score["models"]["staged"]
    assert staged["brier_minus_B3_ci"][1] < 0  # clearly better, on paired resamples
    assert reps["staged"]["brier"].shape == (ev.N_BOOT,)


def test_the_bootstrap_keeps_companion_bills_together():
    clusters = np.array(["g1", "g1", "b3", "b4", "g5", "g5", "g5"])
    for ix in ev._boot_indices(clusters, seed=11)[:50]:
        counts = np.bincount(ix, minlength=clusters.size)
        assert counts[0] == counts[1]
        assert counts[4] == counts[5] == counts[6]


def test_a_checkpoint_with_two_rows_for_one_bill_is_refused():
    table = pl.DataFrame({"bill_key": ["A", "A"], "enacted": [1, 1]})
    with pytest.raises(ValueError, match="one row per bill"):
        ev.score_checkpoint(table, seed=0)


def _fold(staged: float, b3: float) -> dict:
    models = {"staged": {"brier": staged}, "B3": {"brier": b3}}
    return {"checkpoints": {c: {"models": models} for c in ev.CHECKPOINTS}}


def test_folds_that_lose_to_b3_are_named_even_when_the_mean_wins():
    folds = {"2019": _fold(0.20, 0.25), "2020": _fold(0.26, 0.25), "2021": _fold(0.21, 0.24)}
    losing = ev.folds_losing_to_b3(folds)
    assert losing["at_filing"] == [("2020", 0.26, 0.25)]
    assert set(losing) == set(ev.CHECKPOINTS)


def test_the_b3_verdict_always_says_it_is_a_mean_over_folds():
    win = {"brier": 0.2, "log_loss": 0.6, "brier_minus_B3_ci": [-0.02, -0.01],
           "log_loss_minus_B3_ci": [-0.03, -0.02]}  # fmt: skip
    b3 = {"brier": 0.22, "log_loss": 0.63}
    pooled = {c: {"staged": win, "B3": b3} for c in ev.CHECKPOINTS}
    text = ev.verdict_text(pooled)
    assert text.startswith("**On average over the seven folds, the staged model beats B3 at "
                           "every checkpoint**")  # fmt: skip
    tie = dict(win, brier_minus_B3_ci=[-0.01, 0.01])
    pooled["launch"] = {"staged": tie, "B3": b3}
    text = ev.verdict_text(pooled)
    assert "clearly beats B3 only at at_filing, crossover_eve, adjournment_eve" in text
    assert "every checkpoint" not in text


def test_a_bin_is_flagged_only_when_its_forecast_is_outside_the_wilson_interval():
    inside = {"mean_p": 0.25, "wilson_lo": 0.20, "wilson_hi": 0.30}
    low = {"mean_p": 0.25, "wilson_lo": 0.27, "wilson_hi": 0.33}  # forecast too low
    assert ev.miscalibrated_bins([inside, low]) == [low]


def test_reports_refuse_a_result_that_holds_the_test_session(tmp_path, monkeypatch):
    """A saved result with a 2026 fold can never be written out as the 2019-2025 backtest."""
    monkeypatch.setattr(ev, "RESULT", tmp_path / "result.json")
    monkeypatch.setattr(ev, "REPORT_DIR", tmp_path / "reports")
    folds = {str(y): {} for y in range(2019, 2027)}
    with pytest.raises(ValueError, match="not a backtest result"):
        ev.write_reports({"folds": folds})
    assert not (tmp_path / "reports").exists() and not (tmp_path / "result.json").exists()


def test_the_unified_government_folds_come_from_the_political_config():
    # 2020 and 2021: one party held the governorship and both chambers, as in 2027.
    assert ev.unified_government_folds() == ["2020", "2021"]


# ---------------------------------------------------------------- the one-time test (D-06)

from dataclasses import replace  # noqa: E402

from model import splits as sp  # noqa: E402

CONFIG = '{"calibration": {"stages": {"1": "none"}, "headline": "none"}}'


def _test_mode(tmp_path, **kw):
    fold = sp.Fold(2026, tuple(range(2016, 2026)), "LIS")
    base = ev.TestMode("test", fold, tmp_path / "out", tmp_path / "work",
                       reads_test_session=True, logs_result=True,
                       state_file=tmp_path / "state" / "attempts.json")  # fmt: skip
    return replace(base, **kw)


def _clean_git(*args):
    replies = {"status": "", "ls-files": "model/selected_config.json\n", "diff": "",
               "rev-parse": "abc123\n", "show": CONFIG}  # fmt: skip
    return replies[args[0]]


def _preflight(mode, *, confirmed=True, after_crash=False, git=_clean_git):
    return ev.preflight(mode, confirmed=confirmed, after_crash=after_crash, git=git,
                        environment=lambda commit: None)  # fmt: skip


@pytest.fixture
def unlogged(monkeypatch):
    """The state before the one-time test ran. The committed config now says it has run
    (`test_run_logged: true`), which refuses every run first; the tests of the other guards
    pin the earlier state so each guard is still checked on its own."""
    before = replace(sp.load_splits(), test_run_logged=False)
    monkeypatch.setattr(ev, "load_splits", lambda: before)
    return before


@pytest.fixture
def log_targets(tmp_path, monkeypatch, unlogged):
    """Temporary D-06 and splits.yaml, so no test can touch the real ones."""
    decisions, splits_yaml = tmp_path / "DECISIONS.md", tmp_path / "splits.yaml"
    decisions.write_text(f"### D-06\n{ev.TEST_LOG_PLACEHOLDER}\n")
    splits_yaml.write_text("test_session: 2026\ntest_run_logged: false   # comment kept\n")
    monkeypatch.setattr(ev, "DECISIONS", decisions)
    monkeypatch.setattr(ev, "SPLITS_YAML", splits_yaml)
    monkeypatch.setattr(ev, "load_selected", lambda: {
        "calibration": {"stages": {"1": "none"}, "headline": "none"}})  # fmt: skip
    return decisions, splits_yaml


def test_the_rehearsal_is_fold_2025_trained_on_2016_2024_and_writes_only_to_data_local():
    mode = ev.test_mode(rehearsal=True)
    assert mode.fold.target_year == 2025 and mode.fold.train_years == tuple(range(2016, 2025))
    local = ev.REPO_ROOT / "data" / "_local"
    assert mode.out_dir.is_relative_to(local) and mode.work_dir.is_relative_to(local)
    assert not mode.reads_test_session and not mode.logs_result and mode.state_file is None


def test_the_real_run_passes_every_precondition_only_when_all_hold(tmp_path, log_targets):
    clearance = _preflight(_test_mode(tmp_path))
    assert clearance.commit == "abc123" and not (tmp_path / "out").exists()


@pytest.mark.parametrize("problem, message", [
    ("unconfirmed", "--confirm-one-time-test"),
    ("dirty", "not clean"),
    ("untracked_config", "not committed"),
    ("edited_config", "not committed"),
    ("logged", "already true"),
    ("calibrated", "only the 'none' calibrator"),
    ("d06_logged", "already logged"),
    ("flag_line", "exactly one"),
])  # fmt: skip
def test_the_real_run_refuses_when_a_precondition_fails(
    tmp_path, monkeypatch, log_targets, problem, message
):
    decisions, splits_yaml = log_targets

    def git(*args):
        if problem == "dirty" and args[0] == "status":
            return " M model/train.py\n"
        if problem == "untracked_config" and args[0] == "ls-files":
            return ""
        if problem == "edited_config" and args[0] == "diff":
            return "model/selected_config.json\n"
        return _clean_git(*args)

    if problem == "logged":
        logged = replace(sp.load_splits(), test_run_logged=True)
        monkeypatch.setattr(ev, "load_splits", lambda: logged)
    if problem == "calibrated":
        monkeypatch.setattr(ev, "load_selected", lambda: {
            "calibration": {"stages": {"1": "platt"}, "headline": "none"}})  # fmt: skip
    if problem == "d06_logged":  # a stop between the D-06 entry and the flag
        decisions.write_text("### D-06\n- **Test run log:**\n  - entry\n")
    if problem == "flag_line":
        splits_yaml.write_text("test_session: 2026\n")
    mode = _test_mode(tmp_path)
    with pytest.raises(ev.TestRefused, match=message):
        _preflight(mode, confirmed=problem != "unconfirmed", git=git)
    assert not (mode.out_dir / "attempt.json").exists()


def test_the_test_fold_is_refused_once_the_run_is_logged(monkeypatch):
    logged = replace(sp.load_splits(), test_run_logged=True)
    monkeypatch.setattr(ev, "load_splits", lambda: logged)
    with pytest.raises(sp.TestSessionError):
        ev.test_mode(rehearsal=False)


def test_an_earlier_attempt_blocks_a_rerun_unless_after_crash(tmp_path, log_targets):
    mode = _test_mode(tmp_path)
    with pytest.raises(ev.TestRefused, match="no earlier attempt"):
        _preflight(mode, after_crash=True)
    ev._record_attempt(mode, [{"status": "failed", "test_session_read": True,
                               "results_written": False, "commit": "abc000"}])  # fmt: skip
    with pytest.raises(ev.TestRefused, match="earlier attempt exists"):
        _preflight(mode)
    assert _preflight(mode, after_crash=True).commit == "abc123"


@pytest.mark.parametrize("attempt", [
    {"status": "scored"},
    {"status": "complete"},
    {"status": "failed", "results_written": True},  # crashed while writing the reports
])  # fmt: skip
def test_an_attempt_that_scored_the_test_session_is_final(tmp_path, log_targets, attempt):
    mode = _test_mode(tmp_path)
    ev._record_attempt(mode, [{"test_session_read": True, "commit": "abc000", **attempt}])
    with pytest.raises(ev.TestRefused, match="cannot be scored again"):
        _preflight(mode, after_crash=True)


def test_a_rerun_after_a_crash_must_keep_the_first_attempts_configuration(tmp_path, log_targets):
    mode = _test_mode(tmp_path)
    ev._record_attempt(mode, [{"status": "failed", "test_session_read": True,
                               "results_written": False, "commit": "abc000"}])  # fmt: skip

    def git(*args):
        if args[0] == "show" and args[1].startswith("abc000:"):
            return '{"calibration": "an earlier configuration"}'
        return _clean_git(*args)

    with pytest.raises(ev.TestRefused, match="changed since the first attempt"):
        _preflight(mode, after_crash=True, git=git)


def test_deleting_the_reports_copy_of_the_attempt_record_does_not_hide_a_read(
    tmp_path, log_targets
):
    mode = _test_mode(tmp_path)
    ev._record_attempt(mode, [{"status": "failed", "test_session_read": True,
                               "results_written": False, "commit": "abc000"}])  # fmt: skip
    (mode.out_dir / "attempt.json").unlink()
    with pytest.raises(ev.TestRefused, match="earlier attempt exists"):
        _preflight(mode)


def test_the_test_session_is_read_only_with_a_clearance_from_preflight(tmp_path):
    mode = _test_mode(tmp_path)
    forged = ev.Clearance("abc123", object())
    for clearance in (None, forged):
        with pytest.raises(ev.TestRefused, match="clearance"):
            ev.run_test(None, mode, "abc123", clearance)
    assert not (mode.out_dir / "attempt.json").exists()


def test_a_crash_after_the_start_is_recorded_as_a_read_of_the_test_session(tmp_path):
    """The attempt record says test_session_read: true before the first query, so a run that
    dies partway is never mistaken for one that read nothing."""

    class NoDatabase:
        def __getattr__(self, name):
            raise ConnectionError("database gone")

    mode = _test_mode(tmp_path)
    clearance = ev.Clearance("abc123", ev._CLEARANCE_KEY)
    with pytest.raises(ConnectionError):
        ev.run_test(NoDatabase(), mode, "abc123", clearance)
    (attempt,) = ev._read_attempts(mode)
    assert attempt["test_session_read"] is True and attempt["results_written"] is False
    assert attempt["status"] == "failed" and "database gone" in attempt["error"]
    assert mode.state_file.exists() and not (mode.out_dir / "metrics.json").exists()


@pytest.mark.parametrize("problem, message", [
    ("no_rehearsal", "no passing rehearsal"),
    ("dirty_tree", "no passing rehearsal"),
    ("other_commit", "no passing rehearsal"),
    ("not_identical", "no passing rehearsal"),
    ("versions", "package versions"),
])  # fmt: skip
def test_the_real_run_needs_a_passing_rehearsal_at_the_same_commit(
    tmp_path, monkeypatch, problem, message
):
    monkeypatch.setattr(ev.tr, "_import_lightgbm", lambda: None)
    monkeypatch.setattr(ev, "REHEARSAL_DIR", tmp_path)
    record = {"status": "scored", "identical": problem != "not_identical",
              "commit": "other" if problem == "other_commit" else "abc123",
              "versions": {} if problem == "versions" else ev.package_versions(),
              "tree_dirty": " M model/evaluate.py" if problem == "dirty_tree" else ""}  # fmt: skip
    if problem != "no_rehearsal":
        (tmp_path / "attempt.json").write_text(json.dumps({"attempts": [record]}))
    with pytest.raises(ev.TestRefused, match=message):
        ev.check_environment("abc123")


def test_bill_attributes_of_the_test_session_need_the_test_flag():
    with pytest.raises(sp.TestSessionError):
        ev.bill_attributes(None, 2026)


def test_the_d06_rule_decides_each_checkpoint():
    def score(brier_ci, ll_ci):
        return {"models": {"staged": {"brier_minus_B3_ci": brier_ci,
                                      "log_loss_minus_B3_ci": ll_ci}}}  # fmt: skip

    assert ev.test_verdict(score([-0.02, -0.01], [-0.05, -0.01])) == "beats B3"
    assert ev.test_verdict(score([0.01, 0.02], [0.01, 0.05])) == "loses to B3"
    assert ev.test_verdict(score([-0.02, 0.01], [-0.05, -0.01])) == "no clear difference"


def test_logging_the_result_appends_to_d06_once_and_sets_the_flag(log_targets):
    decisions, splits_yaml = log_targets
    ev.append_test_log(decisions, "- **Test run log:**\n  - entry")
    ev.set_test_run_logged(splits_yaml)
    assert "  - entry" in decisions.read_text()
    assert splits_yaml.read_text() == "test_session: 2026\ntest_run_logged: true   # comment kept\n"
    with pytest.raises(RuntimeError, match="already logged"):
        ev.append_test_log(decisions, "again")
    with pytest.raises(RuntimeError):
        ev.set_test_run_logged(splits_yaml)


def test_a_rehearsal_never_logs_a_result(tmp_path):
    with pytest.raises(RuntimeError, match="never logs"):
        ev.log_test_result(_test_mode(tmp_path, name="rehearsal", logs_result=False), {})


def test_the_rehearsal_comparison_fails_when_the_saved_backtest_result_is_missing(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(ev, "RESULT", tmp_path / "missing.json")
    metrics = {"checkpoints": {c: {"models": {m: {"brier": 0.1, "log_loss": 0.3, "auc": 0.7,
               "brier_ci": [0, 1]} for m in ev.MODELS}} for c in ev.CHECKPOINTS}}  # fmt: skip
    committed = json.dumps(metrics, indent=1, sort_keys=True)
    same, report = ev.rehearsal_comparison(
        {"fold": 2025, "metrics": metrics, "party": []}, git=lambda *a: committed
    )
    assert not same and "NOT CHECKED" in report


def test_attempt_records_that_disagree_stop_the_run(tmp_path, log_targets):
    mode = _test_mode(tmp_path)
    ev._record_attempt(mode, [{"status": "scored", "test_session_read": True, "commit": "a"}])
    (mode.out_dir / "attempt.json").write_text(json.dumps({"attempts": [
        {"status": "failed", "test_session_read": True, "commit": "a"}]}))  # fmt: skip
    with pytest.raises(ev.TestRefused, match="differ"):
        _preflight(mode, after_crash=True)


def test_a_refused_run_test_opens_no_database(monkeypatch, capsys, unlogged):
    def refuse(*a, **k):
        raise ev.TestRefused("not today")

    def no_connect(*a, **k):
        raise AssertionError("the database was opened")

    monkeypatch.setattr(ev, "preflight", refuse)
    monkeypatch.setattr(ev.duckdb, "connect", no_connect)
    assert ev.main(["--run-test", "--confirm-one-time-test"]) == 2
    assert "refused, nothing read: not today" in capsys.readouterr().err


def test_the_committed_state_refuses_any_further_run_test(monkeypatch, capsys):
    """After the logged 2026 run, `--run-test` stops at the flag, before the database."""

    def no_connect(*a, **k):
        raise AssertionError("the database was opened")

    monkeypatch.setattr(ev.duckdb, "connect", no_connect)
    assert ev.main(["--run-test", "--confirm-one-time-test", "--after-crash"]) == 2
    assert "already run and is logged" in capsys.readouterr().err
