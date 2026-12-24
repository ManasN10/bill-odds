"""Faults injected into the 2025 replay, one at a time (D-67); run by
`scripts/simulate_session.py --faults`.

Each fault runs the pipeline's own code on a copy (its own audit folder, run folder or fake
bucket), never on the replay's audit log, and records what was injected, what the design says
should happen (docs/DECISIONS.md D-58, D-60, D-66) and what did happen. Results go to
`data/_local/sim_2025/faults.json`.
"""

from __future__ import annotations

import datetime as dt
import json
import random
import shutil
import subprocess
from pathlib import Path
from unittest import mock

import simulate_session as sim

from model import asof as asof_rule
from model import deploy_gate
from pipeline import audit, monitors, schedule

FAULT_DIR = sim.SIM / "faults"
# The replay's Feb 3 run, copied here before the full replay starts, so a fault never reads a
# run folder the replay is rewriting.
FEB03 = FAULT_DIR / "feb03_scores.json"


def _own(work: Path) -> dict:
    """A fault's own as-of warehouse and run folder: faults can run beside the replay."""
    return {"db": work / "asof.duckdb", "runs": work / "runs"}


def _fault(name: str, injected: str, expected: str, observed: str, ok: bool) -> dict:
    sim.log.info("event=fault name=%s ok=%s observed=%s", name, ok, observed)
    return {"fault": name, "injected": injected, "expected": expected, "observed": observed,
            "ok": ok}  # fmt: skip


def stale_history(chain) -> dict:
    day = dt.date(2025, 2, 10)
    work = FAULT_DIR / "stale"
    inputs = sim.day_inputs(day, work, history_lm=sim.eastern(day - dt.timedelta(days=5), 21))
    res = sim.run_day(day, chain, sim.new_audit_dir(work / "audit"), inputs=inputs, **_own(work))
    return _fault(
        "stale History",
        "History.csv last written 5 days before the run (Feb 5, 9 PM)",
        "the as-of rule refuses (lag over 2 days, no option B for 2025): exit 3, held.json, "
        "no snapshot (option A)",
        f"rc={res['rc']}; {res.get('held', 'not held')}",
        res["rc"] == sim.pscore.EXIT_HELD and "history_max_lag_days" in res.get("held", ""),
    )


def missing_file(chain) -> dict:
    day = dt.date(2025, 2, 10)
    work = FAULT_DIR / "missing"
    empty = work / "empty_bronze"
    empty.mkdir(parents=True, exist_ok=True)
    inputs = sim.day_inputs(day, work)
    inputs["history_sha"] = None  # make the rule look History up in bronze, which is empty
    real = asof_rule.loaded_history_sha
    with mock.patch.object(asof_rule, "loaded_history_sha",
                           lambda s, bronze=empty: real(s, bronze)):  # fmt: skip
        res = sim.run_day(
            day, chain, sim.new_audit_dir(work / "audit"), inputs=inputs, **_own(work)
        )
    return _fault(
        "missing file",
        "no History.csv in bronze (a fetch that failed or a file LIS stopped publishing)",
        "the as-of rule refuses: held, nothing written (in the workflow, ingest fails first "
        "and the run fails loud)",
        f"rc={res['rc']}; {res.get('held', 'not held')}",
        res["rc"] == sim.pscore.EXIT_HELD and "no History.csv in bronze" in res.get("held", ""),
    )


def new_column() -> dict:
    from ingest import validate as v

    raw = (sim.REPO_ROOT / "data" / "raw" / "blob" / "20251" / "HISTORY.CSV").read_bytes()
    contract = v.load_contract("lis_blob", "History")
    header, rows, _ = v.parse_for_contract(contract, raw)
    clean = v.check_table(contract, header, rows, session_code=sim.SESSION)
    extra = [*header, "New_Column"]
    problems = v.check_table(contract, extra, [[*r, ""] for r in rows], session_code=sim.SESSION)
    return _fault(
        "new column",
        "the real 2025 History.csv with one extra column, checked in memory (no copy written)",
        "the ingest contract rejects it (exit 2, EXIT_CONTRACT), so the run fails before "
        "anything is built",
        f"unchanged file: {clean or 'valid'}; with the column: {problems}",
        clean == [] and problems == ["unexpected column 'New_Column'"],
    )


class FakeStore(dict):
    def __bool__(self):  # an empty bucket is still a bucket (`store or R2Store()`)
        return True

    def list_keys(self):
        return set(self)

    def get(self, k):
        return self[k]

    def exists(self, k):
        return k in self

    def put_new(self, k, v):
        return self.setdefault(k, v) is v


def failed_deploy_then_retry() -> dict:
    store = FakeStore()
    outs = []
    with mock.patch.object(deploy_gate, "write_outputs", outs.append):
        deploy_gate.main(["check"], store=store)  # 1: new inputs -> deploy
        # the deploy fails: the workflow never reaches `mark`
        deploy_gate.main(["check"], store=store)  # 2: the retry run
        deploy_gate.main(["mark", "--url", "https://example.invalid", "--fingerprint",
                          outs[-1]["fingerprint"]], store=store)  # fmt: skip
        deploy_gate.main(["check"], store=store)  # 3: after a deploy that went live
    seq = [(o["deploy"], o["reason"]) for o in outs]
    return _fault(
        "failed deploy, then retry",
        "a deploy that never went live (no marker), then the next run",
        "the next run deploys the same inputs again; once marked, a later run with the same "
        "inputs does not",
        f"check results in order: {seq}",
        seq
        == [
            ("true", "inputs_changed"),
            ("true", "inputs_changed"),
            ("false", "already_deployed"),
        ],  # fmt: skip
    )


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)


def two_runs_at_once() -> dict:
    """Two runs start from the same audit-log head and both try to push a snapshot."""
    base = FAULT_DIR / "two_runs"
    shutil.rmtree(base, ignore_errors=True)
    remote = base / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "audit-log", str(remote)], check=True)
    seed = base / "seed"
    sim.new_audit_dir(seed)
    (seed / "README").write_text("audit log\n")
    _git(seed, "add", "README")
    _git(seed, "-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qm", "init")
    _git(seed, "push", "-q", str(remote), "HEAD:refs/heads/audit-log")
    run = json.loads((FEB03).read_text())
    results = []
    for name, minute in (("a", 17), ("b", 18)):
        clone = base / name
        subprocess.run(["git", "clone", "-q", "-b", "audit-log", str(remote), str(clone)],
                       check=True)  # fmt: skip
        now = dt.datetime(2025, 2, 4, 11, minute, tzinfo=dt.UTC)
        audit.write(clone, run["scores"], run["manifest"], now)
    for name in ("a", "b"):
        try:
            audit.commit_and_push(base / name, f"run {name}", push=True)
            results.append(f"{name}: pushed")
        except audit.AuditError as exc:
            reason = "non-fast-forward" if "rejected" in str(exc) else str(exc)[-80:]
            results.append(f"{name}: push rejected ({reason})")
    heads = _git(remote, "log", "--oneline", "audit-log").stdout.count("\n")
    return _fault(
        "two runs at once",
        "two runs from the same audit-log head each write and push a snapshot",
        "the first push lands; the second is rejected as not a fast-forward and the run fails "
        "loud (never forced); the workflow's concurrency group should prevent this",
        "; ".join(results) + f"; commits on the remote: {heads}",
        results[0] == "a: pushed" and results[1].startswith("b: push rejected") and heads == 2,
    )


def dropped_run() -> dict:
    dates = asof_rule.calendar_dates(sim.SESSION)
    day = dt.date(2025, 3, 15)  # a Saturday after adjournment: daily cadence
    at = [sim.eastern(day, h, 17) for h in (6, 7, 8)]
    first = schedule.decide(at[0], dates, event="schedule", daily_done=False)
    # the 06:17 run is dropped (GitHub skipped the tick): nothing marks the day done
    second = schedule.decide(at[1], dates, event="schedule", daily_done=False)
    third = schedule.decide(at[2], dates, event="schedule", daily_done=True)
    seq = [(d.run, d.cadence) for d in (first, second, third)]
    return _fault(
        "dropped run",
        "the 06:17 Eastern daily tick on Sat Mar 15 never runs",
        "the 07:17 tick sees no daily run yet and runs it; once marked done, 08:17 does not",
        f"(run, cadence) at 06:17, 07:17, 08:17: {seq}",
        seq[0][0] and seq[1][0] and not seq[2][0],
    )


def late_floor(chain) -> dict:
    day = dt.date(2025, 2, 4)  # crossover
    work = FAULT_DIR / "late_floor"
    late = ("HB1", "Passed House", sim.eastern(day, 23, 30))
    inputs = sim.day_inputs(day, work, late_action=late)
    res = sim.run_day(day, chain, sim.new_audit_dir(work / "audit"), inputs=inputs, **_own(work))
    rule = res.get("as_of_rule", {})
    return _fault(
        "late-night floor action",
        "on crossover day, a Bills.csv version written at 11:30 PM (after History's 9 PM) "
        "shows one more action dated that day",
        "the late-floor guard moves the as-of day back to Feb 3, so no forecast for Feb 4 is "
        "published without that action",
        f"as_of={res.get('as_of')} late_floor={rule.get('late_floor')} rc={res['rc']}",
        res.get("as_of") == "2025-02-03" and rule.get("late_floor") is True,
    )


def bill_count_drop() -> dict:
    a = json.loads((FEB03).read_text())
    rows = list(a["scores"])
    random.Random(7).shuffle(rows)
    cut = {"manifest": a["manifest"], "scores": rows[: int(len(rows) * 0.98)]}
    head = {"model_version": a["manifest"]["model_version"], "as_of": a["manifest"]["as_of"],
            "n_rows": len(rows)}  # the head manifest of the full run  # fmt: skip
    problems = monitors.sanity_problems(cut, head, a["scores"], set(), monitors.config())
    return _fault(
        "bill count drop",
        f"the Feb 3 run with 2% of its {len(rows)} bills removed, against the full run as head",
        "sanity fails (more than 1% fewer bills), so nothing is written to the audit log",
        f"problems: {problems}",
        any("bill" in p.lower() for p in problems),
    )


def clock_change() -> dict:
    """March 9, 2025: clocks went forward at 2 AM. 06:17 Eastern is 11:17 UTC before, 10:17
    UTC after, and the 6 PM History rule follows Eastern time either way."""
    dates = asof_rule.calendar_dates(sim.SESSION)
    before, after = sim.run_time(dt.date(2025, 3, 7)), sim.run_time(dt.date(2025, 3, 9))
    covers = [
        (lm, str(asof_rule.covered_date(lm, 18)))
        for lm in (dt.datetime(2025, 3, 8, 22, 30, tzinfo=dt.UTC),  # 5:30 PM EST
                   dt.datetime(2025, 3, 9, 22, 30, tzinfo=dt.UTC))  # 6:30 PM EDT
    ]  # fmt: skip
    utc_tick = schedule.decide(dt.datetime(2025, 3, 10, 11, 17, tzinfo=dt.UTC), dates,
                               event="schedule", daily_done=True)  # fmt: skip
    obs = (f"runs at {before:%H:%M} and {after:%H:%M} UTC; History at 22:30 UTC covers "
           f"{covers[0][1]} (Mar 8, EST) and {covers[1][1]} (Mar 9, EDT); a tick at 11:17 UTC "
           f"on Mar 10 with the day done runs={utc_tick.run}")  # fmt: skip
    return _fault(
        "March clock change",
        "runs and History files on either side of 2 AM, Mar 9, 2025",
        "06:17 Eastern maps to 11:17 UTC before and 10:17 UTC after; History written at "
        "22:30 UTC covers Mar 7 on Mar 8 (5:30 PM EST) but Mar 9 on Mar 9 (6:30 PM EDT)",
        obs,
        (before.hour, after.hour) == (11, 10)
        and [c for _, c in covers] == ["2025-03-07", "2025-03-09"]
        and not utc_tick.run,
    )


def main(chain) -> int:
    FAULT_DIR.mkdir(parents=True, exist_ok=True)
    out = [stale_history(chain), missing_file(chain), new_column(), failed_deploy_then_retry(),
           two_runs_at_once(), dropped_run(), late_floor(chain), bill_count_drop(),
           clock_change()]  # fmt: skip
    (sim.SIM / "faults.json").write_text(json.dumps(out, indent=1, default=str) + "\n")
    for f in out:
        print(("OK  " if f["ok"] else "FAIL"), f["fault"], "->", f["observed"][:160])
    return 0 if all(f["ok"] for f in out) else 1
