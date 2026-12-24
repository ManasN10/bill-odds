"""Replay the 2025 session through the live pipeline, day by day, on this machine (D-67).

    DYLD_LIBRARY_PATH=$PWD/.venv/lib/python3.12/site-packages/sklearn/.dylibs PYTHONPATH=$PWD \
        .venv/bin/python scripts/simulate_session.py [--days 2025-01-07,2025-02-03] [--plan]
        [--faults] [--compare]

Everything is written under `data/_local/sim_2025/`: the as-of warehouse, each day's run
folder (scores.json, the site's data tree, findings), a git audit log in its own folder, the
movers drafts, and `result.json`. Nothing touches the real audit log, the frozen folder, the
raw archive or the training warehouse.

**The real code path.** Each simulated run calls the pipeline's own functions in the order
the workflow runs them: the schedule gate (`pipeline.schedule.decide`), the as-of rule and
the as-of build, scoring, reconciliation and the site tree (`pipeline.score.run`), the sanity
checks (`pipeline.monitors`), the audit-log write and commit (`pipeline.audit`), the movers
draft (`pipeline.movers`), and at the end the 2027 grading code (`model.grading`) on the
simulated audit log. Four things are supplied from outside, because the live code reads them
from the live session:
- the session (`live_session_code` returns 20251);
- the clock: each run happens at 06:17 Eastern the morning after the as-of day, the daily
  run's time;
- the fetch manifest: History.csv's Last-Modified is set to 9 PM Eastern on the day (LIS
  regenerates it nightly), and Bills.csv is given an evening version and a morning version;
- the model: a chain fitted on 2016-2024 only, the 2025 backtest fold's training sessions,
  cached under `data/_local/sim_2025/chain.pkl`. `load_model` returns it, as a trial model
  that can never publish.

**What each day's inputs are, and what cannot be rebuilt.** The build reads the final 2025
files and cuts them at the end of the day by action date, the rule the leakage replays prove
(tests/test_leakage.py: a replayed day equals the full build). History.csv rows carry their
action dates, so History as of a day is rebuilt exactly, up to actions the clerks entered
later with an earlier date, which no surviving file records. Bills.csv's per-chamber "last
action" columns are rebuilt from the day's events, for the late-floor guard. These cannot be
rebuilt: the hourly Bills, Docket and Vote versions as they stood on the day (only the final
2025 files survive), the real Last-Modified and fetch times, and the undated Bills and
Members fields (patron, introduction date), which come from the one surviving version.

**Days.** A day's run takes about 1.5 minutes (mostly the as-of build), so the default plan is
every day from Jan 6 to Jan 12, the crossover week, the last week, the reconvened session,
and one day a week in between; `--plan` prints it.

**Faults** (`--faults`) are injected one at a time into copies, never into the replay's own
audit log: see `FAULTS` below.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import email.utils
import functools
import hashlib
import json
import logging
import pickle
import shutil
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import duckdb
import polars as pl

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from ingest.build_warehouse import DB_PATH  # noqa: E402
from model import asof as asof_rule  # noqa: E402
from model import grading as gr  # noqa: E402
from model import score_live as sl  # noqa: E402
from pipeline import audit, monitors, movers, schedule  # noqa: E402
from pipeline import score as pscore  # noqa: E402

SESSION, YEAR = "20251", 2025
SIM = REPO_ROOT / "data" / "_local" / "sim_2025"
ASOF_DB = SIM / "asof.duckdb"
PREDICTIONS = REPO_ROOT / "data" / "_local" / "backtest" / "predictions.parquet"
METRICS = REPO_ROOT / "reports" / "backtest" / "2025" / "metrics.json"
EASTERN = ZoneInfo("America/New_York")
MODEL_VERSION = "sim-2025"
log = logging.getLogger("simulate")


# ---------------------------------------------------------------- the plan
def default_days() -> list[dt.date]:
    """Jan 6-12 daily, crossover week, the last week, the reconvened session and the day
    after, plus one day a week between (Sundays and Mondays across the March clock change)."""
    d = dt.date
    out = {d(2025, 1, 6) + dt.timedelta(days=k) for k in range(7)}  # Jan 6-12
    out |= {d(2025, 2, 1) + dt.timedelta(days=k) for k in range(7)}  # crossover Feb 4
    out |= {d(2025, 2, 16) + dt.timedelta(days=k) for k in range(7)}  # adjournment Feb 22
    out |= {d(2025, 1, 19), d(2025, 1, 26), d(2025, 2, 10), d(2025, 3, 1), d(2025, 3, 8),
            d(2025, 3, 9), d(2025, 3, 10), d(2025, 3, 15), d(2025, 3, 22), d(2025, 3, 29),
            d(2025, 4, 2), d(2025, 4, 3)}  # fmt: skip
    return sorted(out)


def run_time(day: dt.date) -> dt.datetime:
    """The daily run: 06:17 Eastern the morning after the as-of day (EST or EDT)."""
    local = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(6, 17), EASTERN)
    return local.astimezone(dt.UTC)


def eastern(day: dt.date, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(hour, minute), EASTERN).astimezone(dt.UTC)


# ---------------------------------------------------------------- the model
def fit_chain():
    """The staged chain fitted on 2016-2024 (the 2025 backtest fold), cached with a key."""
    from model import explain as ex
    from model import train as tr
    from model.splits import backtest_folds

    fold = backtest_folds()[-1]
    assert fold.target_year == YEAR and max(fold.train_years) < YEAR, fold
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        frame = tr.load_frame(con)
    key = {"data": tr.data_fingerprint(frame),
           "selected": hashlib.sha256(tr.SELECTED.read_bytes()).hexdigest(),
           "fold": [fold.target_year, list(fold.train_years)]}  # fmt: skip
    path, key_path = SIM / "chain.pkl", SIM / "chain_key.json"
    if path.exists() and key_path.exists() and json.loads(key_path.read_text()) == key:
        return pickle.loads(path.read_bytes())
    chain = ex.fit_chain(frame, fold, json.loads(tr.SELECTED.read_text()))
    SIM.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pickle.dumps(chain))
    key_path.write_text(json.dumps(key, indent=1))
    return chain


# ---------------------------------------------------------------- the day's inputs
def http_date(t: dt.datetime) -> str:
    return email.utils.format_datetime(t.astimezone(dt.UTC), usegmt=True)


def day_actions(day: dt.date) -> pl.DataFrame:
    """The day's last action per bill and chamber marker, from the 2025 record: the
    "last action" columns Bills.csv would have shown that evening."""
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        return con.sql(
            """SELECT bill_number AS bill_id,
                      CASE WHEN event_type LIKE 'governor%' THEN 'governor'
                           WHEN chamber = 'H' THEN 'house' WHEN chamber = 'S' THEN 'senate'
                           ELSE 'conference' END AS marker,
                      arg_max(raw_text, event_seq) AS action
               FROM fact_bill_event WHERE session_code = ? AND event_date = ?
               GROUP BY ALL""",
            params=[SESSION, day],
        ).pl()


def write_bills_version(folder: Path, day: dt.date, actions: pl.DataFrame, written: dt.datetime,
                        tag: str) -> str:  # fmt: skip
    """One rebuilt Bills.csv version in bronze form (only the columns the late-floor guard
    reads); returns its made-up SHA-256."""
    sha = hashlib.sha256(f"{tag}{day}{written}".encode()).hexdigest()
    cols = {"bill_id": actions["bill_id"].to_list()}
    for m in ("house", "senate", "conference", "governor"):
        mine = actions["marker"] == m
        cols[f"last_{m}_action"] = [a if k else None for a, k in zip(actions["action"], mine,
                                                                     strict=True)]  # fmt: skip
        cols[f"last_{m}_action_date"] = [day if k else None for k in mine]
    frame = pl.DataFrame(
        cols,
        # explicit types: a column with no action that day would otherwise be Parquet's null
        # type, which DuckDB cannot read beside a version where it holds text
        schema_overrides={"bill_id": pl.String}
        | {f"last_{m}_action": pl.String for m in ("house", "senate", "conference", "governor")}
        | {f"last_{m}_action_date": pl.Date for m in ("house", "senate", "conference", "governor")},
    )
    frame = frame.with_columns(pl.lit(sha).alias("source_sha256"),
                               pl.lit(written).alias("fetched_at_utc"))  # fmt: skip
    folder.mkdir(parents=True, exist_ok=True)
    frame.write_parquet(folder / f"{tag}.parquet")
    return sha


def day_inputs(day: dt.date, work: Path, *, history_lm: dt.datetime | None = None,
               late_action: tuple[str, str, dt.datetime] | None = None) -> dict:  # fmt: skip
    """The manifest and rebuilt Bills versions a run on the morning after `day` would see:
    History written at 9 PM, Bills at 6 PM (the day's actions) and 6:05 AM next day (the
    version loaded). `late_action` (bill, text, written) adds a version with one more action
    dated the day, written after History: the late-floor fault."""
    bronze = work / "bills_bronze"
    shutil.rmtree(bronze, ignore_errors=True)
    parts = bronze / f"session_code={SESSION}"
    acts = day_actions(day)
    evening = write_bills_version(parts, day, acts, eastern(day, 18), "evening")
    morning_t = eastern(day + dt.timedelta(days=1), 6, 5)
    morning = write_bills_version(parts, day, acts, morning_t, "morning")
    lm = {evening: eastern(day, 18), morning: morning_t}
    if late_action:
        bill, text, written = late_action
        extra = pl.DataFrame({"bill_id": [bill], "marker": ["house"], "action": [text]})
        late_sha = write_bills_version(parts, day, pl.concat([acts, extra]), written, "late")
        lm[late_sha] = written
    h_sha = asof_rule.loaded_history_sha(SESSION)
    hist_lm = history_lm or eastern(day, 21)
    recs = [{"file": "History", "session_code": SESSION, "status": 200, "sha256": h_sha,
             "fetched_at_utc": run_time(day).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "last_modified": http_date(hist_lm)}]  # fmt: skip
    recs += [{"file": "Bills", "session_code": SESSION, "status": 200, "sha256": s,
              "fetched_at_utc": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "last_modified": http_date(t)}
             for s, t in lm.items()]  # fmt: skip
    manifest = work / "manifest.jsonl"
    manifest.write_text("".join(json.dumps(r) + "\n" for r in recs))
    return {"manifest": manifest, "history_sha": h_sha, "bills_sha": morning, "bronze": bronze}


# ---------------------------------------------------------------- one run
@contextlib.contextmanager
def live_as_2025(chain, inputs: dict, db: Path = ASOF_DB):
    """Point the live pipeline's session, manifest, as-of build and model at the replay."""
    late = functools.partial(asof_rule.late_actions, SESSION, manifest=inputs["manifest"],
                             bronze=inputs["bronze"])  # fmt: skip
    resolve = functools.partial(
        asof_rule.resolve.__wrapped__ if hasattr(asof_rule.resolve, "__wrapped__")
        else asof_rule.resolve,
        manifest=inputs["manifest"], history_sha=inputs["history_sha"],
        bills_sha=inputs["bills_sha"], late=lambda d, t: late(d, t),
    )  # fmt: skip
    build = functools.partial(
        sl.build_live_warehouse.__wrapped__
        if hasattr(sl.build_live_warehouse, "__wrapped__")
        else sl.build_live_warehouse,
        db=db,
    )
    rows = functools.partial(asof_rule.late_action_rows, manifest=inputs["manifest"],
                             bronze=inputs["bronze"])  # fmt: skip
    with (
        mock.patch.object(sl, "live_session_code", lambda *a, **k: SESSION),
        mock.patch.object(asof_rule, "late_action_rows", rows),
        mock.patch.object(asof_rule, "resolve", resolve),
        mock.patch.object(sl, "build_live_warehouse", build),
        mock.patch.object(pscore, "load_model",
                          lambda mode, version=None: (chain, MODEL_VERSION, None)),
    ):  # fmt: skip
        yield


def gate(now: dt.datetime, daily_done: bool = False):
    return schedule.decide(now, asof_rule.calendar_dates(SESSION), event="schedule",
                           daily_done=daily_done)  # fmt: skip


def run_day(day: dt.date, chain, audit_dir: Path, *, now: dt.datetime | None = None,
            inputs: dict | None = None, commit: bool = True, db: Path = ASOF_DB,
            runs: Path = SIM / "runs") -> dict:  # fmt: skip
    """One scheduled run: gate, score (as-of rule, build, scoring, site tree, reconciliation),
    sanity, audit write and commit, movers. Returns what happened and how long each step took."""
    now = now or run_time(day)
    work = SIM / "work" / str(day)
    work.mkdir(parents=True, exist_ok=True)
    inputs = inputs or day_inputs(day, work)
    out = runs / str(day)
    shutil.rmtree(out, ignore_errors=True)
    res: dict = {"day": str(day), "now_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "steps": {}}
    decision = gate(now)
    session_day = schedule.is_session_day(decision.eastern_date,
                                          asof_rule.calendar_dates(SESSION))  # fmt: skip
    res["gate"] = {"run": decision.run, "cadence": decision.cadence, "reason": decision.reason,
                   "session_day": session_day}  # fmt: skip
    t = time.monotonic()
    with live_as_2025(chain, inputs, db):
        rc = pscore.run("rehearsal", audit_dir, out, now=now, session_day=session_day)
    res["steps"]["score"] = round(time.monotonic() - t, 1)
    res["rc"] = rc
    if rc == pscore.EXIT_HELD:
        res["held"] = json.loads((out / "held.json").read_text())["reason"]
        return res
    run = json.loads((out / "scores.json").read_text())
    res["as_of"] = run["manifest"]["as_of"]
    res["as_of_rule"] = run["manifest"]["as_of_rule"]
    res["n_bills"] = len(run["scores"])
    res["n_forecasts"] = sum(r["p_law"] is not None for r in run["scores"])
    res["late_actions"] = run["late_actions"]["count"]
    t = time.monotonic()
    last = audit.head(audit_dir)
    head_m, head_rows = (last[1], audit.read_snapshot(audit_dir, last[1])) if last else (None, [])
    events = (
        monitors.events_since(
            db,
            SESSION,
            dt.date.fromisoformat(head_m["as_of"]),
            dt.date.fromisoformat(res["as_of"]),
        )
        if head_m
        else set()
    )
    problems = monitors.sanity_problems(run, head_m, head_rows, events, monitors.config())
    res["steps"]["sanity"] = round(time.monotonic() - t, 1)
    res["sanity"] = problems
    if problems:
        return res
    t = time.monotonic()
    path = audit.write(audit_dir, run["scores"], run["manifest"], now)
    if commit:
        audit.commit_and_push(audit_dir, f"simulated run {res['now_utc']}", push=False)
    audit.verify(audit_dir)
    res["steps"]["audit"] = round(time.monotonic() - t, 1)
    res["snapshot"] = path.name if path else None
    t = time.monotonic()
    rc_m = movers.main(["--audit-dir", str(audit_dir), "--db", str(db), "--tree",
                        str(out / "web" / "data"), "--out", str(SIM / "movers")])  # fmt: skip
    res["steps"]["movers"] = round(time.monotonic() - t, 1)
    res["movers_rc"] = rc_m
    res["digest_files"] = sorted(p.name for p in (out / "web" / "data").glob("digest/*.json"))
    res["site_files"] = sum(1 for _ in (out / "web" / "data").rglob("*.json"))
    return res


def new_audit_dir(path: Path) -> Path:
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "audit-log", str(path)], check=True)
    return path


# ---------------------------------------------------------------- comparison and grading
def snapshots_frame(audit_dir: Path) -> pl.DataFrame:
    """Every simulated snapshot row, typed as model.grading reads published snapshots."""
    rows = []
    for p in audit.manifests(audit_dir):
        m = json.loads(p.read_text())
        for r in audit.read_snapshot(audit_dir, m):
            rows.append({"bill_key": r["bill_key"], "model_version": m["model_version"],
                         "as_of": dt.date.fromisoformat(m["as_of"]),
                         "generated_at_utc": m["generated_at_utc"], "status": r["status"],
                         "current_stage": int(r["current_stage"]) if r["current_stage"] else None,
                         "p_law": float(r["p_law"]) if r["p_law"] else None,
                         **{f"p{j}": float(r[f"p{j}"]) if r.get(f"p{j}") else None
                            for j in range(1, 5)}})  # fmt: skip
    return pl.DataFrame(rows, schema_overrides={"current_stage": pl.Int32})


def compare(audit_dir: Path) -> dict:
    """The simulated forecast at each checkpoint day against the committed 2025 backtest."""
    snaps = snapshots_frame(audit_dir)
    pred = pl.read_parquet(PREDICTIONS).filter(pl.col("fold") == YEAR)
    out = {}
    for c in ("launch", "crossover_eve", "adjournment_eve"):
        want = pred.filter(pl.col("checkpoint") == c).select(
            "bill_key", "snapshot_date", pl.col("p_staged").alias("p_backtest"),
            pl.col("current_stage").alias("stage_backtest"))  # fmt: skip
        day = want["snapshot_date"][0]
        got = gr.day_last(snaps).filter((pl.col("as_of") == day) & pl.col("p_law").is_not_null())
        j = want.join(got.select("bill_key", "p_law", "current_stage"), on="bill_key", how="full",
                      coalesce=True)  # fmt: skip
        both = j.filter(pl.col("p_law").is_not_null() & pl.col("p_backtest").is_not_null())
        diff = (both["p_law"] - both["p_backtest"]).abs()
        out[c] = {
            "day": str(day),
            "backtest_bills": want.height,
            "simulated_bills": got.height,
            "only_backtest": j.filter(pl.col("p_law").is_null())["bill_key"].to_list(),
            "only_simulated": j.filter(pl.col("p_backtest").is_null())["bill_key"].to_list(),
            "max_abs_diff": float(diff.max()) if both.height else None,
            "n_diff_over_1e-6": int((diff > 1e-6).sum()),
            "stage_differs": both.filter(pl.col("current_stage") != pl.col("stage_backtest"))[
                "bill_key"].to_list(),
        }  # fmt: skip
    return out


def grade(audit_dir: Path) -> dict:
    """The final grade (model.grading) of the simulated snapshots, with official outcomes and
    the backtest's B1-B3, next to the committed 2025 numbers."""
    snaps = snapshots_frame(audit_dir)
    pred = pl.read_parquet(PREDICTIONS).filter(pl.col("fold") == YEAR)
    days = {c: pred.filter(pl.col("checkpoint") == c)["snapshot_date"].unique().item()
            for c in ("launch", "crossover_eve", "adjournment_eve")}  # fmt: skip
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        outcomes = gr.official_outcomes(
            con, SESSION, dt.date(YEAR, 12, 31), Path("/nonexistent"), {}
        ).with_columns(  # fmt: skip
            pl.lit(None, pl.Boolean).alias("has_committee_at_first")
        )
    base = pred.select("bill_key", "checkpoint", "p_B1", "p_B2", "p_B3", *gr.PARTY_GROUPS,
                       pl.lit(MODEL_VERSION).alias("model_version"))  # fmt: skip
    got = gr.final(snaps, outcomes, base, days, year=YEAR)
    want = json.loads(METRICS.read_text())["checkpoints"]
    v = got["versions"][MODEL_VERSION]["checkpoints"]
    return {c: {"simulated": {k: v[c][k] for k in ("n_bills", "base_rate")}
                | {k: v[c]["models"]["staged"][k] for k in ("brier", "log_loss", "auc")},
                "backtest": {k: want[c][k] for k in ("n_bills", "base_rate")}
                | {k: want[c]["models"]["staged"][k] for k in ("brier", "log_loss", "auc")}}
            for c in want if c in v}  # fmt: skip


# ---------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", help="comma-separated as-of days (default: the plan)")
    ap.add_argument("--plan", action="store_true", help="print the default days and stop")
    ap.add_argument("--faults", action="store_true", help="run the injected faults instead")
    ap.add_argument("--compare", action="store_true", help="compare and grade the audit log")
    ap.add_argument("--resume", action="store_true",
                    help="keep the audit log; run only the days not done")  # fmt: skip
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    days = ([dt.date.fromisoformat(x) for x in args.days.split(",")] if args.days
            else default_days())  # fmt: skip
    if args.plan:
        print("\n".join(str(d) for d in days), f"\n{len(days)} days")
        return 0
    SIM.mkdir(parents=True, exist_ok=True)
    if args.faults:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import simulate_faults

        return simulate_faults.main(fit_chain())
    audit_dir = SIM / "audit"
    if args.compare:
        result = {"compare": compare(audit_dir), "grade": grade(audit_dir)}
        (SIM / "compare.json").write_text(json.dumps(result, indent=1, default=str) + "\n")
        print(json.dumps(result, indent=1, default=str))
        return 0
    chain = fit_chain()
    results = []
    if args.resume and (SIM / "result.json").exists():
        # a stopped replay goes on from its first unfinished day, on the same audit log
        results = [r for r in json.loads((SIM / "result.json").read_text()) if r.get("rc") == 0]
        done = {r["day"] for r in results}
        days = [d for d in days if str(d) not in done]
    else:
        new_audit_dir(audit_dir)
    for day in days:
        t = time.monotonic()
        res = run_day(day, chain, audit_dir)
        res["seconds"] = round(time.monotonic() - t, 1)
        results.append(res)
        log.info("event=sim_day %s", json.dumps({k: res.get(k) for k in
                 ("day", "as_of", "rc", "n_forecasts", "seconds", "sanity", "held")}))  # fmt: skip
        (SIM / "result.json").write_text(json.dumps(results, indent=1, default=str) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
