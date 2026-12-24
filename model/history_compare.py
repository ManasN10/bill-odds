"""The D-58 check on option B: once History lists the new bills, how far would the forecasts
have moved had History been there?

    python -m model.history_compare --audit-dir audit [--version v1.0.0] [--threshold 0.10]

Before History.csv is regenerated, option B forecasts every open bill from the hourly Bills.csv
alone (D-58). Bills.csv shows only each chamber's latest action per hourly version, so a bill
can lose an action in between (the referral, most often). This command takes every as-of day
that was published under option B (the audit-log manifests with `as_of_rule.source == "bills"`),
and, for each:

1. checks that today's History covers that day and lists every bill published for it;
2. rebuilds the warehouse as of that day from History (the same as-of build as a live run, so
   History's events replace the provisional ones: `stg_lis_provisional_events` drops every
   provisional event on or before the day History covers);
3. scores it with the model that made the published forecast (its frozen version, checked);
4. compares each bill's published P(law) with the rebuilt one, and gives the reason for every
   move larger than `--threshold`: the actions History records that the hourly file never
   showed, those it showed that History lacks, and any change of stage.

It reports the median, 95th percentile (nearest rank) and maximum of the absolute moves, writes
`report.md` and `moves.csv` under `data/_local/history_compare/`, and never writes to the audit
log: a published snapshot stays exactly as it was (invariant 5). The report is what the owner
publishes, as an incident note on /methodology (D-17).
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import logging
import math
import statistics
import sys
from collections.abc import Callable
from email.utils import parsedate_to_datetime
from pathlib import Path

from model import asof as asof_rule
from pipeline import audit

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT = REPO_ROOT / "data" / "_local" / "history_compare"
MARKERS = ("house", "senate", "conference", "governor")
log = logging.getLogger("model.history_compare")


class NotYet(RuntimeError):
    """History has not caught up with an option B day; nothing to compare yet."""


# ---------------------------------------------------------------- what was published
def option_b_days(audit_dir: Path) -> dict[dt.date, dict]:
    """as-of day -> the last manifest published for it under option B."""
    audit.verify(audit_dir)  # read only, but never from a broken log
    out: dict[dt.date, dict] = {}
    for path in audit.manifests(audit_dir):
        m = json.loads(path.read_text())
        if m.get("as_of_rule", {}).get("source") == "bills":
            day = dt.date.fromisoformat(m["as_of"])
            if day not in out or m["generated_at_utc"] > out[day]["generated_at_utc"]:
                out[day] = m
    return dict(sorted(out.items()))


def published(audit_dir: Path, manifest: dict) -> dict[str, dict]:
    """bill_key -> {p_law, stage} for the bills that had a forecast."""
    return {
        r["bill_key"]: {
            "p_law": float(r["p_law"]),
            "stage": int(r["current_stage"]) if r["current_stage"] else None,
        }
        for r in audit.read_snapshot(audit_dir, manifest)
        if r["p_law"]
    }


# ---------------------------------------------------------------- the two event lists
def _norm(text: str) -> str:
    return " ".join(text.lower().split())


def bills_actions(
    bronze: Path,
    session_code: str,
    through_utc: dt.datetime,
    day: dt.date,
    last_modified: dict[str, dt.datetime],
) -> dict[str, set]:
    """What option B saw: each bill's (date, action) pairs over the Bills.csv versions written
    by the time the snapshot was made, dated on or before the as-of day."""
    import duckdb

    parts = bronze / f"session_code={session_code}"
    if not any(parts.glob("*.parquet")):
        return {}
    union = " UNION ALL ".join(
        f"SELECT trim(bill_id) AS b, last_{m}_action_date AS d, trim(last_{m}_action) AS t, "
        f"source_sha256, fetched_at_utc FROM read_parquet('{parts}/*.parquet')"
        for m in MARKERS
    )
    rows = duckdb.sql(
        f"SELECT b, d, t, source_sha256, fetched_at_utc FROM ({union}) "
        f"WHERE d <= DATE '{day}' AND nullif(t, '') IS NOT NULL"
    ).fetchall()
    out: dict[str, set] = {}
    for b, d, t, sha, fetched in rows:
        if fetched.tzinfo is None:
            fetched = fetched.replace(tzinfo=dt.UTC)
        if last_modified.get(sha, fetched) <= through_utc:
            out.setdefault(b, set()).add((d.isoformat(), _norm(t)))
    return out


def history_actions(con, session_code: str, day: dt.date) -> dict[str, set]:
    """What History records: each bill's (date, action) pairs on or before the as-of day."""
    rows = con.execute(
        """SELECT bill_number, event_date, raw_text FROM fact_bill_event
           WHERE session_code = ? AND event_date <= ? AND NOT is_provisional""",
        [session_code, day],
    ).fetchall()
    out: dict[str, set] = {}
    for b, d, t in rows:
        if t:
            out.setdefault(b, set()).add((d.isoformat(), _norm(t)))
    return out


def reasons(hist: set, bills: set, stage_pub: int | None, stage_hist: int | None) -> list[str]:
    """Why a bill moved, in plain words, from the two action lists."""
    out = []
    if stage_pub != stage_hist:
        out.append(f"stage {stage_pub} under option B, {stage_hist} from History")
    for d, t in sorted(hist - bills):
        out.append(f"History has {t!r} on {d}, which the hourly file never showed")
    for d, t in sorted(bills - hist):
        out.append(f"the hourly file showed {t!r} on {d}, which History does not have")
    return out or [
        "no difference in the recorded actions (the move comes from features "
        "computed from other files or from other bills, such as committee workload)"
    ]


# ---------------------------------------------------------------- the comparison
def nearest_rank(values: list[float], q: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, max(0, math.ceil(q * len(s)) - 1))]


def compare(
    pub: dict[str, dict],
    rebuilt: dict[str, dict],
    why: Callable[[str, dict, dict], list],
    threshold: float,
) -> dict:
    """Moves of the bills forecast both ways; every move over `threshold` gets its reasons."""
    both = sorted(set(pub) & set(rebuilt))
    rows = []
    for k in both:
        move = rebuilt[k]["p_law"] - pub[k]["p_law"]
        rows.append(
            {
                "bill_key": k,
                "published": pub[k]["p_law"],
                "from_history": rebuilt[k]["p_law"],
                "move": move,
                "large": abs(move) > threshold,
                "reasons": why(k, pub[k], rebuilt[k]) if abs(move) > threshold else [],
            }
        )
    moves = [abs(r["move"]) for r in rows]
    stats = {
        "n_compared": len(rows),
        "only_published": sorted(set(pub) - set(rebuilt)),
        "only_rebuilt": sorted(set(rebuilt) - set(pub)),
        "threshold": threshold,
        "n_large": sum(r["large"] for r in rows),
    }
    if moves:
        stats |= {
            "median_abs_move": statistics.median(moves),
            "p95_abs_move": nearest_rank(moves, 0.95),
            "max_abs_move": max(moves),
        }
    return {"stats": stats, "rows": sorted(rows, key=lambda r: -abs(r["move"]))}


def history_ready(con, session_code: str, day: dt.date, cover: dt.date, bills: list[str]) -> None:
    """Refuse until History covers the day and lists every bill published for it."""
    if cover < day:
        raise NotYet(f"History covers {cover}, before the option B day {day}")
    listed = {
        r[0]
        for r in con.execute(
            "SELECT DISTINCT bill_number FROM stg_lis_history WHERE session_code = ?",
            [session_code],
        ).fetchall()
    }
    missing = sorted(b for b in bills if b.split(":", 1)[1] not in listed)
    if missing:
        raise NotYet(
            f"History does not list {len(missing)} of the {len(bills)} bills published "
            f"for {day} yet (e.g. {', '.join(missing[:5])})"
        )


# ---------------------------------------------------------------- the run
def run(
    audit_dir: Path,
    out: Path,
    *,
    threshold: float,
    rebuild: Callable,
    score: Callable,
    bills_seen: Callable,
    history_seen: Callable,
    cover: dt.date,
    ready: Callable,
) -> dict:
    """Compare every option B day. `rebuild(day)` returns a read-only connection to the History
    as-of warehouse; `score(con, day, model_version)` returns bill_key -> {p_law, stage};
    `bills_seen(day, through_utc)` and `history_seen(con, day)` the two action lists."""
    days = option_b_days(audit_dir)
    if not days:
        raise NotYet("the audit log has no option B snapshot")
    out.mkdir(parents=True, exist_ok=True)
    results = {}
    for day, manifest in days.items():
        pub = published(audit_dir, manifest)
        if cover < day:  # before the costly rebuild
            raise NotYet(f"History covers {cover}, before the option B day {day}")
        con = rebuild(day)
        try:
            ready(con, day, cover, list(pub))
            rebuilt = score(con, day, manifest["model_version"])
            hist = history_seen(con, day)
        finally:
            con.close()
        through = dt.datetime.fromisoformat(manifest["generated_at_utc"].replace("Z", "+00:00"))
        seen = bills_seen(day, through)

        def why(key, p, r, hist=hist, seen=seen):
            number = key.split(":", 1)[1]
            return reasons(hist.get(number, set()), seen.get(number, set()), p["stage"], r["stage"])

        results[day.isoformat()] = compare(pub, rebuilt, why, threshold) | {
            "snapshot_generated_at_utc": manifest["generated_at_utc"],
            "model_version": manifest["model_version"],
        }
    write_report(out, results)
    return results


def write_report(out: Path, results: dict) -> None:
    with (out / "moves.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["as_of", "bill_key", "published", "from_history", "move", "reasons"])
        for day, r in results.items():
            for row in r["rows"]:
                w.writerow(
                    [
                        day,
                        row["bill_key"],
                        f"{row['published']:.6f}",
                        f"{row['from_history']:.6f}",
                        f"{row['move']:+.6f}",
                        " | ".join(row["reasons"]),
                    ]
                )
    lines = [
        "# Option B forecasts against History (D-58)",
        "",
        "Each as-of day published from the hourly Bills.csv alone, rebuilt from History "
        "once it listed the bills, scored with the same model. Published snapshots are "
        "unchanged.",
        "",
    ]
    for day, r in results.items():
        s = r["stats"]
        lines += [
            f"## As of {day} (snapshot {r['snapshot_generated_at_utc']}, model "
            f"{r['model_version']})",
            "",
        ]
        if s["n_compared"]:
            lines.append(
                f"- Bills compared: {s['n_compared']}. Absolute move in P(law): median "
                f"{100 * s['median_abs_move']:.1f} points, 95th percentile "
                f"{100 * s['p95_abs_move']:.1f}, maximum {100 * s['max_abs_move']:.1f}."
            )
        lines.append(f"- Moves larger than {100 * s['threshold']:.0f} points: {s['n_large']}.")
        if s["only_published"] or s["only_rebuilt"]:
            lines.append(
                f"- Forecast only under option B: {len(s['only_published'])}; only "
                f"from History: {len(s['only_rebuilt'])}."
            )
        for row in r["rows"]:
            if row["large"]:
                lines.append(
                    f"  - {row['bill_key']}: {100 * row['published']:.1f}% -> "
                    f"{100 * row['from_history']:.1f}%. " + "; ".join(row["reasons"])
                )
        lines.append("")
    (out / "report.md").write_text("\n".join(lines))
    (out / "summary.json").write_text(
        json.dumps({d: r["stats"] for d, r in results.items()}, indent=1, sort_keys=True) + "\n"
    )


# ---------------------------------------------------------------- the real pieces
def _real(session_code: str, version_root: Path, out: Path):
    import duckdb

    from model import frozen
    from model import score_live as sl

    sha = asof_rule.loaded_history_sha(session_code)
    lm = asof_rule.history_last_modified(session_code, sha)
    complete_hour, _ = asof_rule.freshness_config()
    cover = asof_rule.covered_date(lm, complete_hour)
    stamp = lm.strftime("%Y-%m-%dT%H:%M:%SZ")
    chains: dict[str, object] = {}

    def rebuild(day):
        a = asof_rule.AsOf(
            day,
            min(day, cover),
            stamp,
            override=False,
            publishable=False,
            lag_days=0,
            source="history",
        )
        db = sl.build_live_warehouse(a, out / f"asof_{day}.duckdb")
        return duckdb.connect(str(db), read_only=True)

    def score(con, day, version):
        if version not in chains:
            path = frozen.folder(version, version_root)
            frozen.verify_parity(path)  # the same model, checked on this machine
            chains[version] = frozen.load(path)[0]
        a = asof_rule.AsOf(
            day, day, stamp, override=False, publishable=False, lag_days=0, source="history"
        )
        snapshot, _ = sl.score_candidate(con, chains[version], session_code, a)
        return {
            r["bill_key"]: {"p_law": r["p_law"], "stage": r["current_stage"]}
            for r in snapshot
            if r["p_law"] is not None
        }

    lms = {
        sha_: parsedate_to_datetime(r["last_modified"]).astimezone(dt.UTC)
        for sha_, r in asof_rule.first_fetches("Bills", session_code).items()
        if r.get("last_modified")
    }

    def bills_seen(day, through):
        return bills_actions(asof_rule.BRONZE_BILLS, session_code, through, day, lms)

    def ready(con, day, cov, bills):
        history_ready(con, session_code, day, cov, bills)

    return dict(
        rebuild=rebuild,
        score=score,
        bills_seen=bills_seen,
        cover=cover,
        ready=ready,
        history_seen=lambda con, day: history_actions(con, session_code, day),
    )


def main(argv: list[str] | None = None) -> int:
    from model import frozen
    from model.score_live import live_session_code

    ap = argparse.ArgumentParser(prog="model.history_compare", description=__doc__.splitlines()[0])
    ap.add_argument("--audit-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--root", type=Path, default=frozen.FROZEN_ROOT, help="frozen models")
    ap.add_argument("--threshold", type=float, default=0.10, help="a large move, in P(law)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    session = live_session_code()
    try:
        results = run(
            args.audit_dir,
            args.out,
            threshold=args.threshold,
            **_real(session, args.root, args.out),
        )
    except NotYet as exc:
        log.info("event=not_yet reason=%s", exc)
        return 2
    for day, r in results.items():
        log.info("event=compared as_of=%s %s", day, json.dumps(r["stats"], default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
