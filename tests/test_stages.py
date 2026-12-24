"""The /status numbers a run measures itself (D-66): step times from the workflow's marks and
the 7-day history from the bucket's run records."""

from __future__ import annotations

import datetime as dt
import json

from pipeline import monitors, stages

UTC = dt.UTC


def test_each_stage_lasts_until_the_next_mark_and_the_last_until_scoring(tmp_path):
    marks = tmp_path / "stages.txt"
    marks.write_text("restore 100\ningest 130\nnot a mark\nwarehouse 190.5\n")
    got = stages.stage_times(stages.read_marks(marks), end=262.0)
    assert got == [
        {"stage": "restore", "seconds": 30.0},
        {"stage": "ingest", "seconds": 60.5},
        {"stage": "warehouse", "seconds": 71.5},
    ]


def test_no_marks_file_means_no_stage_times(tmp_path):
    assert stages.read_marks(tmp_path / "missing.txt") == []
    assert stages.stage_times([], end=1.0) == []


def test_a_clock_step_backward_is_clipped_to_zero():
    assert stages.stage_times([("a", 10.0)], end=5.0) == [{"stage": "a", "seconds": 0.0}]


def test_history_has_every_one_of_seven_eastern_days_even_without_a_run():
    now = dt.datetime(2027, 1, 20, 4, 30, tzinfo=UTC)  # 11:30 PM Jan 19 Eastern
    runs = [
        {"at_utc": "2027-01-20T03:17:00Z", "run_seconds": 400, "failed": False},  # Jan 19 ET
        {"at_utc": "2027-01-19T15:17:00Z", "run_seconds": 380, "failed": True},
        {"at_utc": "2027-01-15T15:17:00Z", "held": True},
        {"at_utc": "2027-01-01T15:17:00Z"},  # outside the window
    ]
    deploys = [
        {"at_utc": "2027-01-19T15:40:00Z", "lag_minutes": 30},
        {"at_utc": "2027-01-19T18:40:00Z", "lag_minutes": 50},
        {"at_utc": "2027-01-19T20:40:00Z", "lag_minutes": None},  # heartbeat redeploy
    ]
    days = stages.history(runs, deploys, now)
    assert [d["date"] for d in days] == [f"2027-01-{k}" for k in range(13, 20)]
    jan19 = days[-1]
    assert (jan19["runs"], jan19["failed"], jan19["deploys"]) == (2, 1, 3)
    assert jan19["longest_run_seconds"] == 400 and jan19["median_lag_minutes"] == 40
    jan15 = days[2]
    assert jan15["held"] == 1 and jan15["longest_run_seconds"] is None
    assert days[0] == {"date": "2027-01-13", "runs": 0, "failed": 0, "held": 0, "deploys": 0,
                       "longest_run_seconds": None, "median_lag_minutes": None}  # fmt: skip


def test_history_is_empty_before_any_live_run():
    assert stages.history([], [], dt.datetime(2027, 1, 20, tzinfo=UTC)) == []


class _Store(dict):
    def list_keys(self):
        return set(self)

    def get(self, k):
        return self[k]

    def put_new(self, k, v):
        return self.setdefault(k, v) is v


def test_lag_stats_also_writes_the_history_and_run_records_carry_outcome_and_time(
    tmp_path, monkeypatch
):
    now = dt.datetime(2027, 1, 20, 17, 47, tzinfo=UTC)
    store = _Store()
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "stages.txt").write_text(f"restore {now.timestamp() - 300}\n")
    (run_dir / "findings.json").write_text(
        json.dumps({"_run": monitors_run(run_dir, now), "_breaches": {}})
    )
    monkeypatch.setattr(monitors, "latest_fetches", lambda session: {})
    args = ["record", "--run-dir", str(run_dir), "--kind", "run", "--failed", "false"]
    assert monitors.main(args, store=store, now=now) == 0
    (record,) = monitors.store_records(store, monitors.RUNS_PREFIX)
    assert record["run_seconds"] == 300.0 and record["failed"] is False
    assert record["held"] is False
    out = tmp_path / "lag.json"
    assert monitors.main(["lag-stats", "--out", str(out)], store=store, now=now) == 0
    days = json.loads((tmp_path / "history.json").read_text())
    assert len(days) == 7 and days[-1]["runs"] == 1 and days[-1]["longest_run_seconds"] == 300


def monitors_run(run_dir, now):
    return {
        "held": (run_dir / "held.json").exists(),
        "run_seconds": monitors.run_seconds(run_dir / "stages.txt", now),
    }


def test_the_run_starts_at_its_first_mark_not_at_the_scoring_step():
    """With `now` passed as both times, every live status page said "Run time: not recorded"
    (the launch audit, D-67)."""
    now = dt.datetime(2027, 1, 14, 11, 30, tzinfo=dt.UTC)
    first = dt.datetime(2027, 1, 14, 11, 17, 5, tzinfo=dt.UTC).timestamp()
    marks = [("bronze", first + 60), ("restore", first)]
    assert stages.run_started(marks, now) == dt.datetime(2027, 1, 14, 11, 17, 5, tzinfo=dt.UTC)
    assert stages.run_started([], now) == now
    assert stages.run_started([("x", now.timestamp() + 99)], now) == now  # a clock never runs back
