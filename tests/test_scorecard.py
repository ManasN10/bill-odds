"""The scorecard is copied from the committed reports, never recomputed (model/scorecard.py)."""

import datetime as dt

import pytest

from model import scorecard

NOW = dt.datetime(2026, 12, 23, tzinfo=dt.UTC)


def test_the_2026_test_matches_its_logged_result():
    """The D-06 test run log, as written to docs/DECISIONS.md and the model card."""
    t = scorecard.test_2026()
    by = {c.checkpoint: c for c in t.checkpoints}
    assert [c.checkpoint for c in t.checkpoints] == scorecard.CHECKPOINTS
    assert round(by["at_filing"].brier.value, 4) == 0.2167
    assert round(by["at_filing"].brier_b3, 4) == 0.2342
    assert round(by["crossover_eve"].log_loss, 4) == 0.3632
    diff = by["adjournment_eve"].brier_minus_b3
    assert (round(diff.lo, 4), round(diff.hi, 4)) == (-0.0066, -0.0037)
    assert {c.verdict for c in t.checkpoints} == {"beats B3"}
    assert t.commit == "ba19d8d" and t.session_year == 2026
    assert by["at_filing"].n_bills == 2362


def test_the_backtest_means_match_the_model_card():
    b = scorecard.backtest()
    staged = {m.checkpoint: m for m in b.mean if m.model == "staged"}
    assert (staged["at_filing"].brier.value, staged["at_filing"].brier.lo) == (0.2258, 0.2234)
    assert staged["crossover_eve"].brier_skill_vs_b3.value == 0.264
    assert (b.folds_from, b.folds_to) == (2019, 2025)
    worse = {(f.checkpoint, f.fold) for f in b.folds if f.brier > f.brier_b3}
    # The model card's "not in every fold": 2020 three times, 2022 at adjournment eve.
    assert worse == {("at_filing", 2020), ("launch", 2020), ("adjournment_eve", 2020),
                     ("adjournment_eve", 2022)}  # fmt: skip


def test_a_report_whose_table_moved_stops_the_build(tmp_path):
    text = scorecard.BACKTEST_SUMMARY.read_text().replace(
        "## Mean over the seven folds", "## Means"
    )
    broken = tmp_path / "summary.md"
    broken.write_text(text)
    with pytest.raises(scorecard.ReportFormatError, match="Mean over the seven folds"):
        scorecard.backtest(broken)


def test_the_scorecard_is_the_same_every_time():
    assert scorecard.build(NOW) == scorecard.build(NOW)
