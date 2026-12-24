"""The schedule gate (owner, D-60): hourly on session days, daily at 06:17 Eastern otherwise,
across both clock changes and midnight, with a dropped daily tick made up by the next one."""

from __future__ import annotations

import datetime as dt

import pytest

from model.asof import calendar_dates
from pipeline import schedule as sch

DATES = calendar_dates("20271")
UTC = dt.UTC


class MemoryStore:
    def __init__(self):
        self.data: dict[str, bytes] = {}

    def list_keys(self):
        return set(self.data)

    def get(self, key):
        return self.data[key]

    def put_new(self, key, data):
        if key in self.data:
            return False
        self.data[key] = data
        return True


def tick(y, mo, d, h, mi=17):
    return dt.datetime(y, mo, d, h, mi, tzinfo=UTC)


@pytest.mark.parametrize(
    "now, run, cadence",
    [
        (tick(2027, 1, 12, 11), True, "daily"),  # 06:17 EST, day 0 (not a session day)
        (tick(2027, 1, 12, 10), False, "skip"),  # 05:17 EST
        (tick(2027, 1, 13, 5), True, "hourly"),  # 00:17 EST on day 1: the new day counts
        # 23:17 EST on Jan 12, still day 0: with no daily run recorded that day, it makes it up
        (tick(2027, 1, 13, 4), True, "daily"),
        (tick(2027, 2, 27, 23), True, "hourly"),  # adjournment day (estimated), 18:17 EST
        (tick(2027, 2, 28, 11), True, "daily"),  # the day after adjournment
        (tick(2027, 3, 14, 10), True, "daily"),  # 06:17 EDT on the spring-forward day
        (tick(2027, 3, 14, 9), False, "skip"),  # 05:17 EDT
        # 03:17 UTC on Apr 7 is 23:17 EDT on Apr 6: not yet the reconvened day, so the
        # daily rule applies (and runs, as no daily run is recorded in this test)
        (tick(2027, 4, 7, 3), True, "daily"),
    ],
)
def test_gate_by_eastern_date_and_time(now, run, cadence):
    d = sch.decide(now, DATES, event="schedule", daily_done=False)
    assert (d.run, d.cadence) == (run, cadence)


def test_reconvened_day_runs_hourly_in_eastern_daylight_time():
    d = sch.decide(tick(2027, 4, 7, 4), DATES, event="schedule", daily_done=False)  # 00:17 EDT
    assert (d.run, d.cadence, d.eastern_date) == (True, "hourly", dt.date(2027, 4, 7))
    d = sch.decide(tick(2027, 4, 8, 3), DATES, event="schedule", daily_done=False)  # 23:17 EDT
    assert (d.run, d.cadence) == (True, "hourly")


def test_daily_runs_once_and_a_dropped_tick_is_made_up_next_hour():
    first = sch.decide(tick(2027, 1, 5, 11), DATES, event="schedule", daily_done=False)
    assert first.run
    again = sch.decide(tick(2027, 1, 5, 12), DATES, event="schedule", daily_done=True)
    assert not again.run and "done" in again.reason
    late = sch.decide(tick(2027, 1, 5, 13), DATES, event="schedule", daily_done=False)
    assert late.run and late.cadence == "daily"  # 06:17 and 07:17 dropped: 08:17 makes it up


def test_the_fall_back_hour_does_not_double_the_daily_run():
    """On Nov 7, 2027 the 1 AM hour repeats; the daily run is still once, at 06:17 EST."""
    early = [sch.decide(tick(2027, 11, 7, h), DATES, event="schedule", daily_done=False)
             for h in (5, 6, 7, 8, 9, 10)]  # fmt: skip
    assert [d.run for d in early] == [False] * 6  # 01:17 EDT .. 05:17 EST
    assert sch.decide(tick(2027, 11, 7, 11), DATES, event="schedule", daily_done=False).run


def test_manual_runs_always_run():
    d = sch.decide(tick(2027, 1, 5, 3), DATES, event="workflow_dispatch", daily_done=True)
    assert (d.run, d.cadence) == (True, "manual")


def test_a_naive_time_is_refused():
    with pytest.raises(ValueError, match="naive"):
        sch.decide(dt.datetime(2027, 1, 5, 11, 17), DATES, event="schedule", daily_done=False)


def test_gate_cli_reads_and_writes_the_daily_record(tmp_path, monkeypatch):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    store = MemoryStore()
    now = tick(2027, 1, 5, 11)
    assert sch.main(["gate", "--event", "schedule"], store=store, now=now) == 0
    assert "run=true\ncadence=daily" in out.read_text()
    sch.main(["mark-daily", "--run-id", "42"], store=store, now=now)
    assert sch.daily_key(dt.date(2027, 1, 5)) in store.data
    out.write_text("")
    sch.main(["gate", "--event", "schedule"], store=store, now=now + dt.timedelta(hours=1))
    assert "run=false" in out.read_text()
    # marking twice keeps the first record (write-once)
    sch.main(["mark-daily", "--run-id", "43"], store=store, now=now)
    assert b'"42"' in store.data[sch.daily_key(dt.date(2027, 1, 5))]
