"""When the pipeline runs (owner, D-60): hourly on session days, daily at 06:17 Eastern otherwise.

    python -m pipeline.schedule gate [--event schedule|workflow_dispatch] [--mark-daily]

GitHub's cron runs in UTC and has no time zones, so the workflow fires every hour at minute 17
(`17 * * * *`) and this gate decides, in Eastern time, whether the tick does anything:

- **Session days** (day 1 through adjournment, and the reconvened-session day, all from
  `config/session_calendar.yaml`): every tick runs. Overnight ticks are cheap and catch History's
  nightly regeneration as soon as it lands. Ticks on the session's Eastern dates count, so the
  midnight-to-1 AM tick belongs to the new day.
- **Other days**: one run, the first tick at or after 06:17 Eastern with no daily run done yet
  that day. Normally that is the 06:17 tick itself (11:17 UTC in winter, 10:17 UTC in summer);
  if GitHub drops it, as scheduled runs sometimes are, the next tick makes it up.
- **Manual runs** (workflow_dispatch) always run.

The record of a day's run is `_pipeline/daily/<Eastern date>.json` in the private bucket,
written write-once after a successful run (`--mark-daily`). Rehearsals never write it.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from model.asof import CALENDAR_YAML, calendar_dates

EASTERN = ZoneInfo("America/New_York")
DAILY_AT = dt.time(6, 17)
DAILY_PREFIX = "_pipeline/daily/"
log = logging.getLogger("pipeline.schedule")


@dataclass(frozen=True)
class Decision:
    run: bool
    cadence: str  # "hourly", "daily", "manual" or "skip"
    eastern_date: dt.date
    reason: str


def session_days(dates: dict) -> tuple[dt.date, dt.date, dt.date | None]:
    return dates["day_1"], dates["adjournment_sine_die"], dates.get("reconvened_session")


def is_session_day(day: dt.date, dates: dict) -> bool:
    first, last, reconvened = session_days(dates)
    return first <= day <= last or day == reconvened


def decide(now_utc: dt.datetime, dates: dict, *, event: str, daily_done: bool) -> Decision:
    """Whether a tick at `now_utc` runs. `daily_done`: today's daily run has already happened."""
    if now_utc.tzinfo is None:
        raise ValueError("a naive datetime has no time zone; pass UTC")
    local = now_utc.astimezone(EASTERN)
    today = local.date()
    if event == "workflow_dispatch":
        return Decision(True, "manual", today, "manual run")
    if is_session_day(today, dates):
        return Decision(True, "hourly", today, "session day: every hour")
    if local.time() < DAILY_AT:
        return Decision(
            False, "skip", today, f"before {DAILY_AT:%H:%M} Eastern on a non-session day"
        )
    if daily_done:
        return Decision(False, "skip", today, "today's daily run is done")
    return Decision(True, "daily", today, "first tick at or after 06:17 Eastern today")


def daily_key(day: dt.date) -> str:
    return f"{DAILY_PREFIX}{day.isoformat()}.json"


def write_outputs(values: dict[str, str]) -> None:
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.writelines(f"{k}={v}\n" for k, v in values.items())


def main(argv: list[str] | None = None, *, store=None, now: dt.datetime | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline.schedule", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gate", help="should this tick run?")
    g.add_argument("--event", default=os.environ.get("GITHUB_EVENT_NAME", "schedule"))
    g.add_argument("--session", default="20271")
    g.add_argument("--calendar", type=Path, default=CALENDAR_YAML)
    m = sub.add_parser("mark-daily", help="record that today's daily run succeeded")
    m.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID", "local"))
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    now = now or dt.datetime.now(dt.UTC)
    if store is None:
        from ingest.archive_sync import R2Store

        store = R2Store()
    if args.cmd == "mark-daily":
        day = now.astimezone(EASTERN).date()
        record = {"eastern_date": str(day), "run_id": args.run_id,
                  "at_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ")}  # fmt: skip
        written = store.put_new(daily_key(day), (json.dumps(record) + "\n").encode())
        log.info("event=daily_marked day=%s new=%s", day, str(written).lower())
        return 0
    dates = calendar_dates(args.session, args.calendar)
    today = now.astimezone(EASTERN).date()
    done = daily_key(today) in store.list_keys() if args.event != "workflow_dispatch" else False
    d = decide(now, dates, event=args.event, daily_done=done)
    log.info("event=gate run=%s cadence=%s eastern_date=%s reason=%r", str(d.run).lower(),
             d.cadence, d.eastern_date, d.reason)  # fmt: skip
    write_outputs({"run": str(d.run).lower(), "cadence": d.cadence,
                   "session_day": str(is_session_day(today, dates)).lower()})  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
