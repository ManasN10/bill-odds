"""The live pipeline's scoring step (D-60): the frozen model, by the as-of rule, staged for review.

    python -m pipeline.score --mode rehearsal|publish --audit-dir audit --out RUN

Writes, and never publishes:
- `RUN/scores.json`: the run record (mode, as-of rule, model version, the frozen manifest's
  hash, inputs, package versions, the late actions the build left out, D-66) and one row per
  bill, the snapshot's content;
- `RUN/web/data/`: the site's whole data tree, validated against the contract and reconciled
  value for value with those rows (model/reconcile.py), so the site can only show what the
  snapshot will record. Its status.json carries the step times from `RUN/stages.txt` plus
  this step's own two, rows per warehouse table, and `RUN/history.json` (D-66);
- `RUN/held.json` instead, when the as-of rule refuses (exit 3): option A, the last good
  forecasts stay live with the stale notice (D-58, invariant 9).

The audit log is written after this step and before the tree goes live (pipeline/audit.py,
then the deploy), so a published number always has its snapshot first.

**Which model.** `publish` loads the frozen version `config/site.yaml` names and re-checks its
reference scores on this machine (model/frozen.py). A `rehearsal` uses that frozen model too
when there is one; before the freeze it fits a trial chain here, into data/_local, marked
`rehearsal-<commit>`, which can never be published (pipeline/guard.py).

**Trajectories** are the published ones: each as-of day's last snapshot in the audit log, plus
this run's forecast. The 24-hour change on the site is today's minus the previous as-of day's,
the number the snapshot's delta_24h also records.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
import time
from pathlib import Path

import duckdb
import yaml

from model import asof as asof_rule
from model import frozen
from pipeline import audit, guard
from pipeline import stages as stage_clock

REPO_ROOT = Path(__file__).resolve().parents[1]
SITE_YAML = REPO_ROOT / "config" / "site.yaml"
TRIAL_DIR = REPO_ROOT / "data" / "_local" / "rehearsal" / "frozen"
EXIT_HELD = 3
log = logging.getLogger("pipeline.score")


def load_model(mode: str, *, version: str | None, root: Path = frozen.FROZEN_ROOT):
    """(chain, model_version, frozen manifest sha256 or None)."""
    if version and (root / version / "manifest.json").exists():
        path = root / version
        frozen.verify_parity(path)  # hashes, versions and this machine's scores
        chain, _ = frozen.load(path)
        return chain, version, frozen.sha256(path / "manifest.json")
    if mode == "publish":
        raise guard.Refused(f"no frozen model {version!r} to publish with")
    import shutil

    from model.score_live import _git
    from model.train import DB_PATH

    trial = TRIAL_DIR / "v0.0.0"
    if trial.exists():
        shutil.rmtree(trial)
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        frozen.freeze(trial, "v0.0.0", con, allow_dirty=True)
    chain, _ = frozen.load(trial)
    return chain, f"rehearsal-{_git('rev-parse', 'HEAD')[:7]}", None


def stale_after(session_day: bool, path: Path = SITE_YAML) -> int:
    pub = yaml.safe_load(path.read_text())["publish"]
    key = "stale_after_minutes_in_session" if session_day else "stale_after_minutes"
    return int(pub[key])


def hourly_until_tomorrow(session_code: str, now: dt.datetime, session_day: bool) -> bool:
    """Whether the tree built now will be followed by hourly runs through the night: only on a
    session day followed by another. After the last session day (adjournment, the reconvened
    day) the next run is the 06:17 daily, about ten hours after the last heartbeat, so the
    in-session limit of 480 minutes put a false "out of date" notice on every page the next
    morning (the launch audit, D-67)."""
    from pipeline import schedule

    if not session_day:
        return False
    tomorrow = now.astimezone(schedule.EASTERN).date() + dt.timedelta(days=1)
    return schedule.is_session_day(tomorrow, asof_rule.calendar_dates(session_code))


def site_scores(snapshot: list[dict], details: list[dict], stages: dict, trajectories: dict):
    """The scorer's rows in the shape model.publish.build_payloads reads."""
    by_key = {d["bill_key"]: d for d in details}
    out = []
    for r in snapshot:
        d = by_key.get(r["bill_key"])
        s = {
            "bill_key": r["bill_key"],
            "status": r["status"],
            "current_stage": (
                r["current_stage"]
                if r["current_stage"] is not None
                else stages.get(r["bill_key"], 0)
            ),
            "p_law": r["p_law"],
            "trajectory": trajectories.get(r["bill_key"], []),
        }
        if d is not None:
            s["forecast_as_of"] = d["features_as_of"]
            s["stage_probabilities"] = d["stage_probabilities"]
            s["drivers"] = {"up": d["up"], "down": d["down"]}
        out.append(s)
    return out


def check_not_backward(as_of: dt.date, audit_dir: Path) -> None:
    """The as-of day never moves backward: a day already published with some of its data is
    not followed by forecasts for the day before (they would replace a fuller record in the
    trajectories and the 24-hour change). Holding is the safe answer (option A)."""
    last = audit.head(audit_dir)
    if last and as_of < dt.date.fromisoformat(last[1]["as_of"]):
        raise asof_rule.AsOfError(
            f"as-of {as_of} is before the last published as-of "
            f"{last[1]['as_of']}; the day never moves backward"
        )


LATE_ACTIONS_LISTED = 200  # the count is always whole; the list stops here


def late_record(session_code: str, a: asof_rule.AsOf, *, late_rows=None) -> dict:
    """The provisional actions dated the day History covers but first written after History
    (D-66): the build left them out, because History is trusted for that day. Logged in every
    run record so the owner can decide after the first session week whether the late floor
    should cover more days. Under option B History's day is long past, so the list is empty."""
    late_rows = late_rows or asof_rule.late_action_rows
    after = dt.datetime.fromisoformat(a.history_last_modified_utc.replace("Z", "+00:00"))
    rows = late_rows(session_code, a.history_cover_date, after)
    return {
        "day": str(a.history_cover_date),
        "history_last_modified_utc": a.history_last_modified_utc,
        "late_floor": a.late_floor,
        "count": len(rows),
        "actions": rows[:LATE_ACTIONS_LISTED],
    }


def run(
    mode: str,
    audit_dir: Path,
    out: Path,
    *,
    now: dt.datetime,
    session_day: bool,
    version: str | None = None,
) -> int:
    from ingest.build_warehouse import model_row_counts
    from model import evaluate as ev
    from model import publish, reconcile
    from model import score_live as sl

    out.mkdir(parents=True, exist_ok=True)
    session_code = sl.live_session_code()
    clock = time.monotonic()
    marks = stage_clock.read_marks(out / "stages.txt")  # the workflow's steps before this one
    timed = stage_clock.stage_times(marks, now.timestamp()) if marks else []
    try:
        a = asof_rule.resolve(session_code, now, bills_only=True)
        check_not_backward(a.as_of, audit_dir)
        db = sl.build_live_warehouse(a)
        timed.append({"stage": "as-of build", "seconds": round(time.monotonic() - clock, 1)})
        clock = time.monotonic()
        if a.source == "bills":
            with duckdb.connect(str(db), read_only=True) as con:
                asof_rule.check_bills_only(con, session_code)
    except asof_rule.AsOfError as exc:
        held = {"held": True, "reason": str(exc), "at_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
        (out / "held.json").write_text(json.dumps(held, indent=1) + "\n")
        log.error("event=held reason=%s", exc)
        return EXIT_HELD
    log.info("event=as_of %s", " ".join(f"{k}={v}" for k, v in a.to_json().items()))
    chain, model_version, frozen_sha = load_model(mode, version=version)
    audit.verify(audit_dir)
    with duckdb.connect(str(db), read_only=True) as con:
        snapshot, details = sl.score_candidate(con, chain, session_code, a)
        today = [
            {"bill_key": r["bill_key"], "as_of": str(a.as_of), "p_law": r["p_law"]}
            for r in snapshot
        ]
        trajectories = audit.trajectories(audit_dir, session_code, today)
        stages = sl.stage_as_of(con, session_code, a.as_of)
        payload = {
            "model": "staged",
            "session_code": session_code,
            "model_version": model_version,
            "as_of": a.as_of.isoformat(),
            "scores": site_scores(snapshot, details, stages, trajectories),
        }
        notice = publish.bills_only_notice() if a.source == "bills" else None
        lag_path = out / "lag.json"  # written before this step by pipeline.monitors lag-stats
        lag = json.loads(lag_path.read_text()) if lag_path.exists() else None
        hist_path = out / "history.json"  # the same step, from the bucket's run records
        history = json.loads(hist_path.read_text()) if hist_path.exists() else []
        timed.append({"stage": "scoring", "seconds": round(time.monotonic() - clock, 1)})
        payloads = publish.build_payloads(
            con,
            payload,
            now,
            stage_clock.run_started(marks, now),
            preview=None,
            data_notice=notice,
            stale_after_minutes=stale_after(hourly_until_tomorrow(session_code, now, session_day)),
            pipeline_lag=lag,
            stages=timed,
            tables=model_row_counts(db),
            history=history,
        )
        snap_p = {r["bill_key"].split(":", 1)[1]: audit.fmt(r["p_law"]) for r in snapshot}
        publish.stage_tree(
            payloads, out / "web" / "data", check=lambda t: reconcile.check(t, con, snap_p)
        )
    manifest = {
        "model_version": model_version,
        "session_code": session_code,
        "as_of": str(a.as_of),
        "as_of_rule": a.to_json(),
        "publishable": mode == "publish" and frozen_sha is not None,
        "frozen_manifest_sha256": frozen_sha,
        "git_sha": sl._git("rev-parse", "HEAD"),
        "inputs": {"lis_files": sl.input_hashes(session_code)},
        "versions": ev.package_versions(),
    }
    rows = [
        {k: r[k] for k in ("bill_key", "status", "current_stage", "p_law", "p1", "p2", "p3", "p4")}
        for r in snapshot
    ]
    record = {
        "mode": mode,
        "generated_at_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "manifest": manifest,
        "late_actions": late_record(session_code, a),
        "stages": timed,
        "scores": rows,
    }
    (out / "scores.json").write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")
    log.info(
        "event=scored mode=%s model=%s as_of=%s source=%s bills=%d forecasts=%d late_actions=%d",
        mode,
        model_version,
        a.as_of,
        a.source,
        len(rows),
        sum(r["p_law"] is not None for r in rows),
        record["late_actions"]["count"],
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline.score", description=__doc__.splitlines()[0])
    ap.add_argument("--mode", choices=("rehearsal", "publish"), required=True)
    ap.add_argument("--audit-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--session-day", choices=("true", "false"), default="false")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    try:
        return run(
            args.mode,
            args.audit_dir,
            args.out,
            now=now,
            session_day=args.session_day == "true",
            version=guard.configured_version(),
        )
    except (guard.Refused, frozen.FrozenError, audit.AuditError) as exc:
        log.error("event=refused reason=%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
