"""Checks inside every run (Phase 5.4, D-60): LIS freshness, our own lag, sanity, new wording,
and the governor-stage bills overdue for their record.

    python -m pipeline.monitors sanity    --run-dir RUN --audit-dir audit     # stops a bad run
    python -m pipeline.monitors findings  --run-dir RUN [--no-store]          # issues to sync
    python -m pipeline.monitors lag-stats --out RUN/lag.json [--no-store]     # for status.json
    python -m pipeline.monitors record    --run-dir RUN --kind run|deploy [--url URL]

Each check returns *findings*, one per problem type, active or clear; `pipeline/issues.py` turns
them into GitHub issues (one open issue per type, updated in place, closed when it clears;
owner, D-60). The run's own record goes to the private bucket (`_pipeline/runs/`), so the next
run can tell a second breach in a row from a first, and deploys record their lag
(`_pipeline/lag/`) for the 7-day figures on status.json.

**Freshness.** Limits are in `config/site.yaml` (`monitors`). History.csv older than 30 hours on
a session day is a breach, except while D-58 option B sets the as-of day: then History is
expected to be old and its age is no alarm (owner, D-60). The hourly files are checked only in
session hours on session days (LIS does not regenerate them overnight, nor before the
session, when some do not exist yet): a missing file, a missing Last-Modified, or one older
than 3 hours is a breach. An issue opens after two breaches in a row, so one late hourly file
does not page anyone.

**Sanity** (fails the run before anything is written to the audit log): every open bill has a
finite probability strictly between 0 and 1; the number of bills is not down more than 1% from
the last snapshot; at most 2% of the bills open in both moved more than 30 points with no
recorded action since the last snapshot's as-of day (a new model version is exempt, since it
is scored separately, D-18).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import math
import os
import statistics
import sys
from dataclasses import asdict, dataclass, field
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from pipeline import audit, stages

REPO_ROOT = Path(__file__).resolve().parents[1]
SITE_YAML = REPO_ROOT / "config" / "site.yaml"
MANIFEST = REPO_ROOT / "data" / "raw" / "_manifest.jsonl"
EASTERN = ZoneInfo("America/New_York")
RUNS_PREFIX = "_pipeline/runs/"
LAG_PREFIX = "_pipeline/lag/"
log = logging.getLogger("pipeline.monitors")


@dataclass
class Finding:
    type: str  # one issue per type
    active: bool
    title: str
    body: str = ""
    details: dict = field(default_factory=dict)


def config(path: Path = SITE_YAML) -> dict:
    return yaml.safe_load(path.read_text())["monitors"]


# ---------------------------------------------------------------- freshness
def latest_fetches(session_code: str, path: Path = MANIFEST) -> dict[str, dict]:
    """file -> its latest fetch record, LIS files of the session only."""
    out: dict[str, dict] = {}
    for line in path.read_text().splitlines() if path.exists() else []:
        r = json.loads(line)
        if r.get("session_code") != session_code or r.get("source_era") != "lis_blob":
            continue
        if r["file"] not in out or r["fetched_at_utc"] > out[r["file"]]["fetched_at_utc"]:
            out[r["file"]] = r
    return out


def in_session_hours(now: dt.datetime, session_day: bool, cfg: dict) -> bool:
    start, end = cfg["session_hours_et"]
    return session_day and start <= now.astimezone(EASTERN).hour < end


def freshness_breaches(
    fetches: dict[str, dict], now: dt.datetime, *, session_day: bool, option_b: bool, cfg: dict
) -> dict[str, str]:
    """file -> why it breaches its limit, for this run."""
    out = {}
    hourly = in_session_hours(now, session_day, cfg)
    for name in sorted(set(fetches) | ({"History"} if session_day else set())):
        r = fetches.get(name)
        is_history = name == "History"
        if is_history and (option_b or not session_day):
            continue  # option B: History is expected to be old (owner, D-60)
        if not is_history and not hourly:
            continue
        limit = cfg["history_max_hours"] if is_history else cfg["hourly_max_hours"]
        if r is None or r.get("status") == 404:
            out[name] = "not found on LIS"
        elif not r.get("last_modified"):
            out[name] = "no Last-Modified header"
        else:
            age = (now - parsedate_to_datetime(r["last_modified"])).total_seconds() / 3600
            if age > limit:
                out[name] = f"last modified {age:.1f} hours ago (limit {limit})"
    return out


def freshness_finding(now_breaches: dict[str, str], previous: dict[str, str] | None) -> Finding:
    """Active when a file breached in this run and the one before (two in a row)."""
    both = {f: why for f, why in now_breaches.items() if previous and f in previous}
    body = "\n".join(f"- `{f}.csv`: {why}" for f, why in sorted(both.items()))
    return Finding(
        "lis-freshness",
        bool(both),
        "LIS files are not current",
        f"Two runs in a row found these files out of date:\n\n{body}\n",
        both,
    )


def option_b_active(session_code: str, now: dt.datetime, run: dict | None) -> bool:
    """While option B may set the day (through `bills_only_asof_until`, owner D-60), a stale
    History is expected. Read from the calendar, not only from this run's scores: a held run
    or one with nothing new has no scores, and must not raise the History alarm either."""
    from model import asof

    if run and run["manifest"]["as_of_rule"].get("source") == "bills":
        return True
    until = asof.calendar_dates(session_code).get("bills_only_asof_until")
    return until is not None and now.astimezone(EASTERN).date() <= until


# ---------------------------------------------------------------- sanity
def moved_without_event(
    now_rows: list[dict], head_rows: list[dict], events: set[str], threshold: float
) -> list[str]:
    """Bills open in both whose probability moved more than `threshold` with no recorded
    action since the head snapshot's as-of day."""
    before = {r["bill_key"]: float(r["p_law"]) for r in head_rows if r.get("p_law")}
    return sorted(
        r["bill_key"]
        for r in now_rows
        if r["p_law"] is not None
        and r["bill_key"] in before
        and abs(r["p_law"] - before[r["bill_key"]]) > threshold
        and r["bill_key"] not in events
    )


def sanity_problems(
    run: dict, head: dict | None, head_rows: list[dict], events: set[str], cfg: dict
) -> list[str]:
    rows, problems = run["scores"], []
    bad = [
        r["bill_key"]
        for r in rows
        if r["status"] == "open"
        and r["p_law"] is not None
        and not (math.isfinite(r["p_law"]) and 0 < r["p_law"] < 1)
    ]
    if bad:
        problems.append(f"{len(bad)} probabilities outside (0, 1) or not finite: {bad[:5]}")
    if any(r["status"] == "open" and r["p_law"] is None for r in rows):
        problems.append("an open bill has no probability")
    if head is not None:
        n_head, n_now = head["n_rows"], len(rows)
        if n_now < n_head * (1 - cfg["max_bill_count_drop"]):
            problems.append(
                f"bill count fell from {n_head} to {n_now} (more than "
                f"{cfg['max_bill_count_drop']:.0%})"
            )
        if head["model_version"] == run["manifest"]["model_version"]:
            moved = moved_without_event(rows, head_rows, events, cfg["big_move"])
            n_open = sum(r["p_law"] is not None for r in rows) or 1
            if len(moved) / n_open > cfg["max_share_big_moves"]:
                problems.append(
                    f"{len(moved)} of {n_open} bills moved more than "
                    f"{cfg['big_move']:.0%} points with no recorded action: "
                    f"{moved[:10]}"
                )
    return problems


def events_since(db: Path, session_code: str, after: dt.date, through: dt.date) -> set[str]:
    import duckdb

    with duckdb.connect(str(db), read_only=True) as con:
        rows = con.execute(
            """SELECT DISTINCT bill_key FROM fact_bill_event
               WHERE session_code = ? AND event_date > ? AND event_date <= ?""",
            [session_code, after, through],
        ).fetchall()
    return {r[0] for r in rows}


def unmapped_finding(db: Path, session_code: str) -> Finding:
    """New action wording in the live session that no pattern in action_patterns.csv maps."""
    import duckdb

    with duckdb.connect(str(db), read_only=True) as con:
        rows = con.execute(
            """SELECT marker, normalized_text, n_rows, example_bill_key, example_text
               FROM stg_unmapped_actions WHERE session_code = ?
               ORDER BY n_rows DESC, normalized_text""",
            [session_code],
        ).fetchall()
    body = "\n".join(f"- `{m}` {t!r}: {n} rows, e.g. {k} ({ex!r})" for m, t, n, k, ex in rows)
    return Finding(
        "unmapped-actions",
        bool(rows),
        "New LIS action wording to map",
        "These action texts match no pattern in `sql/seeds/action_patterns.csv`; "
        f"their events count as unknown until mapped:\n\n{body}\n",
        {"n_strings": len(rows)},
    )


def overdue_finding(status: dict) -> Finding:
    rows = status.get("overdue_records") or []
    body = "\n".join(
        f"- {r['bill_number']}: governor's deadline {r['deadline_date']}, {r['days_past']} days ago"
        for r in rows
    )
    return Finding(
        "overdue-records",
        bool(rows),
        "Bills still awaiting the governor's record",
        "Look these up on LIS; the site shows them as awaiting the official record "
        f"(D-56):\n\n{body}\n",
        {"n": len(rows)},
    )


def held_finding(run_dir: Path) -> Finding:
    path = run_dir / "held.json"
    held = json.loads(path.read_text()) if path.exists() else None
    reason = held["reason"] if held else ""
    return Finding(
        "forecast-held",
        held is not None,
        "Forecasts are on hold",
        "The as-of rule refused, so no new forecasts were published and the site "
        f"keeps the last good ones with its stale notice (D-58 option A):\n\n> {reason}\n",
    )


# ---------------------------------------------------------------- lag
def lag_stats(records: list[dict], now: dt.datetime, cfg: dict) -> dict | None:
    """7-day median, 95th percentile and maximum of LIS Last-Modified -> live, in minutes."""
    since = now - dt.timedelta(days=cfg["lag_window_days"])
    lags = sorted(
        r["lag_minutes"]
        for r in records
        if r.get("lag_minutes") is not None
        and dt.datetime.fromisoformat(r["at_utc"].replace("Z", "+00:00")) >= since
    )
    if not lags:
        return None
    p95 = lags[min(len(lags) - 1, math.ceil(0.95 * len(lags)) - 1)]  # nearest-rank percentile
    target = cfg["lag_target_minutes"]
    return {
        "window_days": cfg["lag_window_days"],
        "n_deploys": len(lags),
        "median_minutes": round(statistics.median(lags), 1),
        "p95_minutes": round(p95, 1),
        "max_minutes": round(lags[-1], 1),
        "target_minutes": target,
        "share_within_target": round(sum(x <= target for x in lags) / len(lags), 3),
    }


def newest_lis_change(fetches: dict[str, dict]) -> dt.datetime | None:
    """The newest Last-Modified among the hourly LIS files (History's nightly time aside)."""
    times = [
        parsedate_to_datetime(r["last_modified"])
        for f, r in fetches.items()
        if f != "History" and r.get("last_modified") and r.get("status") in (200, 304)
    ]
    return max(times) if times else None


def run_seconds(marks_path: Path, now: dt.datetime) -> float | None:
    """Seconds from the run's first stage mark to now (the findings step, after scoring and
    the sanity checks); None when the run kept no marks."""
    marks = stages.read_marks(marks_path)
    return round(max(0.0, now.timestamp() - marks[0][1]), 1) if marks else None


# ---------------------------------------------------------------- bucket records
def store_records(store, prefix: str) -> list[dict]:
    return [
        json.loads(store.get(k))
        for k in sorted(k for k in store.list_keys() if k.startswith(prefix))
    ]


def put_record(store, prefix: str, now: dt.datetime, record: dict) -> str:
    key = f"{prefix}{now:%Y%m%dT%H%M%SZ}.json"
    store.put_new(key, (json.dumps(record, sort_keys=True) + "\n").encode())
    return key


def _store(no_store: bool):
    if no_store:
        return None
    from ingest.archive_sync import R2Store

    return R2Store()


def main(argv: list[str] | None = None, *, store=None, now: dt.datetime | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline.monitors", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sanity")
    s.add_argument("--run-dir", type=Path, required=True)
    s.add_argument("--audit-dir", type=Path, required=True)
    s.add_argument(
        "--db", type=Path, default=REPO_ROOT / "data" / "_local" / "live" / "asof.duckdb"
    )
    f = sub.add_parser("findings")
    f.add_argument("--run-dir", type=Path, required=True)
    f.add_argument("--session-day", choices=("true", "false"), default="false")
    f.add_argument(
        "--db", type=Path, default=REPO_ROOT / "data" / "_local" / "live" / "asof.duckdb"
    )
    f.add_argument("--no-store", action="store_true", help="rehearsal: no previous-run record")
    g = sub.add_parser("lag-stats")
    g.add_argument("--out", type=Path, required=True)
    g.add_argument("--no-store", action="store_true")
    g.add_argument("--history-out", type=Path, help="default: history.json beside --out")
    r = sub.add_parser("record")
    r.add_argument("--run-dir", type=Path, required=True)
    r.add_argument("--kind", choices=("run", "deploy"), required=True)
    r.add_argument("--url")
    r.add_argument("--failed", choices=("true", "false"), help="run records: the outcome")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    now = now or dt.datetime.now(dt.UTC).replace(microsecond=0)
    cfg = config()
    from model.score_live import live_session_code

    session = live_session_code()

    if args.cmd == "sanity":
        run = json.loads((args.run_dir / "scores.json").read_text())
        last = audit.head(args.audit_dir)
        head, head_rows = (
            (last[1], audit.read_snapshot(args.audit_dir, last[1])) if last else (None, [])
        )
        events = (
            events_since(
                args.db,
                session,
                dt.date.fromisoformat(head["as_of"]),
                dt.date.fromisoformat(run["manifest"]["as_of"]),
            )
            if head
            else set()
        )
        problems = sanity_problems(run, head, head_rows, events, cfg)
        finding = Finding(
            "sanity",
            bool(problems),
            "Forecasts failed the sanity checks",
            "Nothing was published:\n\n" + "\n".join(f"- {p}" for p in problems),
        )
        (args.run_dir / "sanity.json").write_text(json.dumps(asdict(finding), indent=1) + "\n")
        for p in problems:
            log.error("event=sanity_failed problem=%r", p)
        log.info("event=sanity ok=%s", str(not problems).lower())
        return 1 if problems else 0

    store = store if store is not None else _store(getattr(args, "no_store", False))
    if args.cmd == "lag-stats":
        records = store_records(store, LAG_PREFIX) if store else []
        stats = lag_stats(records, now, cfg)
        args.out.write_text(json.dumps(stats) + "\n")
        log.info("event=lag_stats %s", json.dumps(stats))
        runs = store_records(store, RUNS_PREFIX) if store else []
        days = stages.history(runs, records, now)  # D-66: [] before any live run
        (args.history_out or args.out.with_name("history.json")).write_text(json.dumps(days) + "\n")
        log.info("event=history days=%d runs=%d", len(days), len(runs))
        return 0

    fetches = latest_fetches(session)
    run_path = args.run_dir / "scores.json"
    run = json.loads(run_path.read_text()) if run_path.exists() else None
    option_b = option_b_active(session, now, run)
    if args.cmd == "record":
        record = {
            "at_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "run_id": os.environ.get("GITHUB_RUN_ID"),
            "kind": args.kind,
        }
        if args.kind == "run":
            prior = args.run_dir / "findings.json"
            found = json.loads(prior.read_text()) if prior.exists() else {}
            record["freshness_breaches"] = found.get("_breaches", {})
            record["late_actions"] = found.get("_late_actions")
            record |= found.get("_run") or {}  # held, run_seconds (D-66)
            if args.failed is not None:
                record["failed"] = args.failed == "true"
            put_record(store, RUNS_PREFIX, now, record)
        else:
            # The publish job has no data/raw: the run job's findings carry the time.
            carried = args.run_dir / "findings.json"
            stamp_in = (
                json.loads(carried.read_text()).get("_newest_lis_utc") if carried.exists() else None
            )
            newest = (
                dt.datetime.fromisoformat(stamp_in.replace("Z", "+00:00"))
                if stamp_in
                else newest_lis_change(fetches)
            )
            previous = store_records(store, LAG_PREFIX)
            last_newest = previous[-1].get("newest_lis_utc") if previous else None
            stamp = newest and newest.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            # Only a deploy carrying newer LIS data measures lag; a heartbeat redeploy of old
            # data would count hours of waiting for LIS as our delay.
            fresh = stamp is not None and (last_newest is None or stamp > last_newest)
            record |= {
                "url": args.url,
                "newest_lis_utc": stamp,
                "lag_minutes": round((now - newest).total_seconds() / 60, 1) if fresh else None,
            }
            put_record(store, LAG_PREFIX, now, record)
        log.info("event=recorded kind=%s %s", args.kind, json.dumps(record, sort_keys=True))
        return 0

    session_day = args.session_day == "true"
    breaches = freshness_breaches(fetches, now, session_day=session_day, option_b=option_b, cfg=cfg)
    runs = store_records(store, RUNS_PREFIX) if store else []
    previous = runs[-1].get("freshness_breaches") if runs else None
    findings = [freshness_finding(breaches, previous), held_finding(args.run_dir)]
    if run is not None and args.db.exists():
        findings.append(unmapped_finding(args.db, session))
    status_path = args.run_dir / "web" / "data" / "status.json"
    if status_path.exists():
        findings.append(overdue_finding(json.loads(status_path.read_text())))
    sanity_path = args.run_dir / "sanity.json"
    if sanity_path.exists():
        findings.append(Finding(**json.loads(sanity_path.read_text())))
    newest = newest_lis_change(fetches)
    out = {f.type: asdict(f) for f in findings} | {
        "_breaches": breaches,
        "_newest_lis_utc": newest and newest.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        # carried to the bucket's run record by `record --kind run` (D-66)
        "_late_actions": run.get("late_actions") if run else None,
        "_run": {
            "held": (args.run_dir / "held.json").exists(),
            "run_seconds": run_seconds(args.run_dir / "stages.txt", now),
        },
    }
    (args.run_dir / "findings.json").write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    for f in findings:
        log.info("event=finding type=%s active=%s", f.type, str(f.active).lower())
    return 0


if __name__ == "__main__":
    sys.exit(main())
