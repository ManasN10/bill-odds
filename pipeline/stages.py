"""How long each step of a run took, and the 7-day run history, for status.json (D-66).

**Stage times.** Each timed workflow step appends one line, `<stage> <unix seconds>`, to
`RUN/stages.txt` as it starts (a shell `echo`, so the clock costs nothing). A stage lasts from
its mark to the next one; the last workflow stage ends when scoring starts. `pipeline.score`
then adds its own two stages, the as-of build and the scoring, timed in Python. Steps after
scoring (sanity, audit log, site build, deploy) finish after status.json is written, so they
appear in the next day's history as part of the run's total, not here.

**History.** The bucket keeps one record per live run (`_pipeline/runs/`) and one per deploy
(`_pipeline/lag/`). `history` folds them into one row per Eastern day for the last 7 days,
oldest first, with every day present: a day with no run shows zeros, never a gap, so a dropped
run is visible. Before the first live run there are no records and the list is empty, which
the page says plainly.
"""

from __future__ import annotations

import datetime as dt
import statistics
from pathlib import Path
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")
HISTORY_DAYS = 7


def run_started(marks: list[tuple[str, float]], now: dt.datetime) -> dt.datetime:
    """When the run began: its first mark (the workflow's first step), else `now`. The status
    page's run time is the time from there to the site build; passing `now` for both, as the
    scoring step once did, made every live run read 0 seconds, "not recorded" (the launch
    audit, D-67)."""
    if not marks:
        return now
    return min(now, dt.datetime.fromtimestamp(int(min(t for _, t in marks)), dt.UTC))


def read_marks(path: Path) -> list[tuple[str, float]]:
    """(stage, start in unix seconds) in file order; a malformed line is skipped, since a
    clock must never fail a run."""
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) == 2:
            try:
                out.append((parts[0], float(parts[1])))
            except ValueError:
                continue
    return out


def stage_times(marks: list[tuple[str, float]], end: float) -> list[dict]:
    """Each stage's seconds: from its mark to the next, the last one to `end`. A negative
    span (a clock step backward) is clipped to zero rather than shown."""
    if not marks:
        return []
    bounds = [t for _, t in marks[1:]] + [end]
    return [
        {"stage": name, "seconds": round(max(0.0, stop - start), 1)}
        for (name, start), stop in zip(marks, bounds, strict=True)
    ]


def _utc(stamp: str) -> dt.datetime:
    return dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def history(
    runs: list[dict], deploys: list[dict], now: dt.datetime, days: int = HISTORY_DAYS
) -> list[dict]:
    """One row per Eastern day, the last `days` days through today, oldest first; [] when the
    bucket has no record at all (no live run yet)."""
    if not runs and not deploys:
        return []
    today = now.astimezone(EASTERN).date()
    span = [today - dt.timedelta(days=k) for k in range(days - 1, -1, -1)]
    rows = {
        d: {"runs": 0, "failed": 0, "held": 0, "deploys": 0, "seconds": [], "lags": []}
        for d in span
    }
    for r in runs:
        d = _utc(r["at_utc"]).astimezone(EASTERN).date()
        if d in rows:
            row = rows[d]
            row["runs"] += 1
            row["failed"] += bool(r.get("failed"))
            row["held"] += bool(r.get("held"))
            if r.get("run_seconds") is not None:
                row["seconds"].append(float(r["run_seconds"]))
    for r in deploys:
        d = _utc(r["at_utc"]).astimezone(EASTERN).date()
        if d in rows:
            rows[d]["deploys"] += 1
            if r.get("lag_minutes") is not None:
                rows[d]["lags"].append(float(r["lag_minutes"]))
    return [
        {
            "date": d.isoformat(),
            "runs": v["runs"],
            "failed": v["failed"],
            "held": v["held"],
            "deploys": v["deploys"],
            "longest_run_seconds": max(v["seconds"]) if v["seconds"] else None,
            "median_lag_minutes": round(statistics.median(v["lags"]), 1) if v["lags"] else None,
        }
        for d, v in rows.items()
    ]
