"""The day's movers, drafted for the owner to review and post (prompt 07, section 7.4).

    python -m pipeline.movers --audit-dir audit --db data/_local/live/asof.duckdb \
        [--tree web/public/data] [--out data/_local/social]

Writes `movers-YYYY-MM-DD.md`: the bills whose chance of becoming law moved the most between
the last snapshot of the previous as-of day and the last snapshot of this one (same model
version), each with the recorded actions in between that explain it. It is a file only: nothing
is posted, and the owner edits and approves it.

Wording is neutral by construction (invariant 7): the same sentence template for every bill,
no party, no adjectives, the state's own action text in quotation marks, and "rose" or "fell"
for the direction. A move with no recorded action says so plainly.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
from pathlib import Path

from pipeline import audit

log = logging.getLogger("pipeline.movers")
TOP = 5
MIN_MOVE = 0.05  # 5 points: smaller moves are not news


def day_last_snapshots(audit_dir: Path) -> dict[tuple[str, str], dict]:
    """(model_version, as_of) -> the last manifest of that day."""
    out: dict[tuple[str, str], dict] = {}
    for path in audit.manifests(audit_dir):
        m = json.loads(path.read_text())
        key = (m["model_version"], m["as_of"])
        if key not in out or m["generated_at_utc"] > out[key]["generated_at_utc"]:
            out[key] = m
    return out


def moves(audit_dir: Path) -> tuple[str, str, list[dict]] | None:
    """(previous day, day, movers) for the newest as-of day and the one before it, by the
    newest snapshot's model version; None until two days exist."""
    audit.verify(audit_dir)
    days = day_last_snapshots(audit_dir)
    if not days:
        return None
    version = max(days.values(), key=lambda m: m["generated_at_utc"])["model_version"]
    mine = sorted(d for v, d in days if v == version)
    if len(mine) < 2:
        return None
    prev, today = mine[-2], mine[-1]
    before = {
        r["bill_key"]: float(r["p_law"])
        for r in audit.read_snapshot(audit_dir, days[(version, prev)])
        if r["p_law"]
    }
    out = []
    for r in audit.read_snapshot(audit_dir, days[(version, today)]):
        if r["p_law"] and r["bill_key"] in before:
            p = float(r["p_law"])
            out.append(
                {
                    "bill_key": r["bill_key"],
                    "before": before[r["bill_key"]],
                    "after": p,
                    "move": p - before[r["bill_key"]],
                }
            )
    out = [m for m in out if abs(m["move"]) >= MIN_MOVE]
    out.sort(key=lambda m: (-abs(m["move"]), m["bill_key"]))
    return prev, today, out[:TOP]


def events_between(con, bill_keys: list[str], after: str, through: str) -> dict[str, list]:
    """The recorded actions of each bill dated after `after` and up to `through`, in order."""
    if not bill_keys:
        return {}
    rows = con.execute(
        """SELECT bill_key, event_date, raw_text FROM fact_bill_event
           WHERE bill_key IN (SELECT unnest(?)) AND event_date > ? AND event_date <= ?
           ORDER BY bill_key, event_date, event_seq""",
        [bill_keys, after, through],
    ).fetchall()
    out: dict[str, list] = {}
    for k, d, t in rows:
        if t:
            out.setdefault(k, []).append((d, t.strip()))
    return out


def pct(p: float) -> str:
    """The site's rule: whole percentages, never 0% or 100%."""
    v = round(100 * p)
    return "<1%" if v < 1 else ">99%" if v > 99 else f"{v}%"


def sentence(m: dict, title: str | None, events: list) -> str:
    number = m["bill_key"].split(":", 1)[1]
    name = f"{number} ({title})" if title else number
    verb = "rose" if m["move"] > 0 else "fell"
    line = (
        f"- {name}: its chance of becoming law {verb} from {pct(m['before'])} to {pct(m['after'])}"
    )
    if events:
        acts = "; ".join(f"\u201c{t}\u201d ({d:%b} {d.day})" for d, t in events)
        return f"{line}, after {acts}."
    return (
        f"{line}. No action was recorded for it in between; the change comes from the "
        "calendar or from other bills."
    )


def draft(prev: str, today: str, movers: list[dict], events: dict, titles: dict) -> str:
    day = dt.date.fromisoformat(today)
    head = [
        f"# Movers as of {day:%B} {day.day}, {day.year}",
        "",
        "Draft for review; not posted. Each chance is the model's estimate from past sessions.",
        "",
    ]
    if not movers:
        return "\n".join(
            head + [f"No bill moved by {round(100 * MIN_MOVE)} points or more since {prev}.", ""]
        )
    body = [
        sentence(m, titles.get(m["bill_key"].split(":", 1)[1]), events.get(m["bill_key"], []))
        for m in movers
    ]
    return "\n".join(
        head + body + ["", "Source: Virginia LIS data files; forecasts by Bill Odds.", ""]
    )


def titles_from(tree: Path | None) -> dict[str, str]:
    path = tree / "bills" / "index.json" if tree else None
    if not path or not path.exists():
        return {}
    return {b["bill_number"]: b["title_short"] for b in json.loads(path.read_text())["bills"]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline.movers", description=__doc__.splitlines()[0])
    ap.add_argument("--audit-dir", type=Path, required=True)
    ap.add_argument("--db", type=Path, required=True, help="the as-of warehouse of the day")
    ap.add_argument("--tree", type=Path, default=None, help="the web tree, for short titles")
    ap.add_argument("--out", type=Path, default=Path("data/_local/social"))
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    found = moves(args.audit_dir)
    if found is None:
        log.info("event=no_movers reason=fewer than two as-of days in the audit log")
        return 0
    prev, today, movers = found
    import duckdb

    with duckdb.connect(str(args.db), read_only=True) as con:
        events = events_between(con, [m["bill_key"] for m in movers], prev, today)
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"movers-{today}.md"
    path.write_text(draft(prev, today, movers, events, titles_from(args.tree)))
    log.info("event=movers_drafted path=%s n=%d", path, len(movers))
    return 0


if __name__ == "__main__":
    sys.exit(main())
