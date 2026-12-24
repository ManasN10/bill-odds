"""Which stale limit a run's tree carries (pipeline/score.py). The in-session limit assumes
hourly runs follow; after the last session day they do not, and the limit put a false "out of
date" notice on every page the next morning (the launch audit, D-67)."""

from __future__ import annotations

import datetime as dt

from model import asof
from pipeline import score
from pipeline.schedule import EASTERN


def at(day: dt.date, hour: int = 20) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(hour, 17), EASTERN).astimezone(dt.UTC)


def test_the_in_session_limit_only_when_hourly_runs_continue_overnight():
    dates = asof.calendar_dates("20271")
    first, last = dates["day_1"], dates["adjournment_sine_die"]
    assert score.hourly_until_tomorrow("20271", at(first), session_day=True)
    assert not score.hourly_until_tomorrow("20271", at(last), session_day=True)  # sine die
    assert not score.hourly_until_tomorrow(
        "20271", at(dates["reconvened_session"]), session_day=True
    )
    assert not score.hourly_until_tomorrow(
        "20271", at(first - dt.timedelta(days=3)), session_day=False
    )
    # 11:17 PM Eastern on the next-to-last day is already the last day in UTC: Eastern decides
    eve = last - dt.timedelta(days=1)
    assert score.hourly_until_tomorrow("20271", at(eve, 23), session_day=True)
    assert score.stale_after(False) > score.stale_after(True)
