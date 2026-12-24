"""Score every in-scope bill of the live session with a published model.

    uv run python -m model.score_live --model baseline2 --dry-run
    python -m model.score_live --model candidate --dry-run [--as-of YYYY-MM-DD]

Two paths. `baseline2` is the walking skeleton the daily pipeline runs (D-51); it is unchanged.
`candidate` is the staged model (D-55) scored the way v1.0 will be, as a dry run: see "The
candidate" below. Its own output goes to data/_local/live/ only.

For each in-scope bill of the live session (config/splits.yaml `live_session`):
- **open bills** get p_law = the model's probability as of the warehouse's last day of data,
  plus a trajectory: the same model applied to each of the bill's forecast rows (the spine);
- **resolved bills** (enacted, failed, incorporated, continued) get no probability: the site
  shows their outcome instead.

**Training/serving parity (invariant 1).** The live stage is computed by the same rule as the
`current_stage` feature: the highest milestone M1-M3 among the bill's events dated on or before
the as-of day. `tests/test_baselines.py` checks the two agree on historical rows.

Output: `data/_local/scores/<model>.json` (one row per bill). Only `--dry-run` exists until
Phase 5, when CI writes the real snapshots (invariant 5: local runs never touch the audit log).

**The candidate** (3.9, a dry run until the v1.0 freeze in Phase 7):
1. **As-of date** (`model/asof.py`, D-50 as amended): the last day History.csv covers, or a
   dry-run override that is never publishable.
2. **As-of build**: the warehouse rebuilt as it stood at the end of that day, into
   data/_local/live/asof.duckdb, with the SQL assertions on (except those tagged
   `full_history`). Provisional events on or before the day History covers are dropped for
   bills History lists (D-50).
3. **Features**: `splits.live_frame`, the training reader's SELECT of the same table, then
   `matrix.add_congestion`, as in training. Before day 1 a bill is scored on its latest
   forecast row (the spine has rows on filing day, every 7th day back from day 0, and day 0);
   from day 1, on the as-of day's row, and a bill without one is past a deadline.
4. **Model**: `explain.fit_chain` with the committed configuration, fitted on 2016-2025 with
   the test fold's weights: the model the one-time 2026 test scored (owner, 2026-12-22).
5. **Outputs** in data/_local/live/: a snapshot (forecasts.csv.gz and a hash-chained
   manifest), stage probabilities and drivers (stage_drivers.json, beside the snapshot), and
   the web data tree (web/data/, contract v2: the same stage probabilities and drivers, a bill
   past its deadline as "awaiting official record"). The tree is marked as a preview, so the
   site labels it on every page; `scripts/preview_web_data.py` copies it into web/public/data.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import logging
import pickle
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import polars as pl
import yaml

from ingest.build_warehouse import DB_PATH, build_variant
from model import asof as asof_rule
from model.baselines import BASELINE2_CSV, load_rates

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCAL_SCORES = REPO_ROOT / "data" / "_local" / "scores"
SPLITS_YAML = REPO_ROOT / "config" / "splits.yaml"
MODELS = {"baseline2": "baseline2-v0"}  # model name -> published model_version
CHOICES = (*MODELS, "candidate")
LIVE_DIR = REPO_ROOT / "data" / "_local" / "live"
LIVE_DB = LIVE_DIR / "asof.duckdb"
CANDIDATE_DIR = LIVE_DIR / "candidate"
LIVE_SNAPSHOTS = LIVE_DIR / "snapshots"
LIVE_WEB = LIVE_DIR / "web" / "data"
FULL_HISTORY = "tag:full_history"  # assertions true only of the full data (D-50)
SNAPSHOT_COLUMNS = ("bill_key", "model_version", "as_of_utc", "current_stage", "p_law",
                    "p1", "p2", "p3", "p4", "status", "delta_24h")  # fmt: skip
# Override runs (a review as of another day) keep their own snapshots, chain and web tree, so
# they can never mix with, or be mistaken for, runs by the rule.
OVERRIDE_DIR = LIVE_DIR / "override"
# The fitted chain is reused only while these files are unchanged (and the data, config and
# package versions): code that fits or applies the models.
CHAIN_CODE = ("model/train.py", "model/matrix.py", "model/calibrate.py", "model/explain.py")

log = logging.getLogger("model.score_live")


@dataclass
class BillScore:
    bill_key: str
    bill_number: str
    status: str  # open | enacted | failed | incorporated | continued
    current_stage: int
    is_short_session: bool
    p_law: float | None  # None for resolved bills
    trajectory: list[tuple[str, float]] = field(default_factory=list)  # (ISO date, p)


class NoRateError(ValueError):
    """An open bill sits in a (session length, stage) cell the model has no rate for."""


def rate_for(rates: dict[tuple[bool, int], float], is_short: bool, stage: int, bill: str) -> float:
    """Baseline 2's rate for one bill, or an error that names the bill.

    The rates cover stages 0-3. An open bill at stage 4 (a chapter, yet not resolved) means the
    outcome label and the event log disagree, which a person must look at (invariant 9). A bare
    KeyError would stop the run without saying which bill or why.
    """
    try:
        return rates[(bool(is_short), int(stage))]
    except KeyError:
        raise NoRateError(
            f"{bill}: no Baseline 2 rate for stage {stage} "
            f"(is_short_session={bool(is_short)}); rates cover stages 0-3, so an open bill here "
            "means its outcome label and its events disagree"
        ) from None


def live_session_code(splits_path: Path = SPLITS_YAML) -> str:
    """The live regular session, e.g. 2027 -> '20271'."""
    return f"{int(yaml.safe_load(splits_path.read_text())['live_session'])}1"


def stage_as_of(con: duckdb.DuckDBPyConnection, session_code: str, as_of: date) -> dict[str, int]:
    """current_stage per bill on `as_of`: the highest milestone among events dated <= as_of.

    The same rule as feat_bill_day's current_stage (its [3] and [4] CTEs).
    """
    rows = con.execute(
        """
        SELECT bill_key,
               coalesce(max(CASE milestone WHEN 'M1' THEN 1 WHEN 'M2' THEN 2 WHEN 'M3' THEN 3
                                           WHEN 'M4' THEN 4 END), 0)
        FROM fact_bill_event
        WHERE session_code = ? AND event_date <= ?
        GROUP BY bill_key
        """,
        [session_code, as_of],
    ).fetchall()
    return {k: int(s) for k, s in rows}


def score_session(
    con: duckdb.DuckDBPyConnection, session_code: str, rates: dict[tuple[bool, int], float]
) -> tuple[date, list[BillScore]]:
    """Baseline 2 for every in-scope bill of the session, as of its last day of data."""
    as_of, short = con.execute(
        """SELECT data_through_date, scheduled_length_days < 60
           FROM dim_session WHERE session_code = ?""",
        [session_code],
    ).fetchone()
    stages = stage_as_of(con, session_code, as_of)
    bills = con.execute(
        """
        SELECT b.bill_key, b.bill_number, o.terminal_class
        FROM dim_bill AS b JOIN label_bill_outcome AS o USING (bill_key)
        WHERE b.session_code = ? AND b.is_in_scope
        ORDER BY b.bill_number
        """,
        [session_code],
    ).fetchall()
    # The trajectory: the model on each of the bill's forecast rows (end-of-day features).
    history: dict[str, list[tuple[str, float]]] = {}
    for key, d, stage, is_short in con.execute(
        """SELECT bill_key, snapshot_date, current_stage, is_short_session FROM feat_bill_day
           WHERE session_code = ? AND snapshot_date <= ? ORDER BY bill_key, snapshot_date""",
        [session_code, as_of],
    ).fetchall():
        history.setdefault(key, []).append((d.isoformat(), rate_for(rates, is_short, stage, key)))

    scores = []
    for key, number, terminal in bills:
        stage = stages.get(key, 0)
        is_open = terminal == "open"
        p = rate_for(rates, short, stage, number) if is_open else None
        trajectory = history.get(key, [])
        if is_open and (not trajectory or trajectory[-1][0] != as_of.isoformat()):
            trajectory = [*trajectory, (as_of.isoformat(), p)]
        scores.append(BillScore(key, number, terminal, stage, bool(short), p, trajectory))
    return as_of, scores


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", choices=sorted(CHOICES), default="baseline2")
    parser.add_argument(
        "--dry-run", action="store_true", help="write to data/_local/ only (until Phase 5)"
    )
    parser.add_argument(
        "--as-of", type=date.fromisoformat, default=None,
        help="candidate, dry run only: score as of this day (never publishable)",
    )  # fmt: skip
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not args.dry_run:
        parser.error("only --dry-run exists until Phase 5: CI alone writes snapshots")
    if args.model == "candidate":
        return run_candidate(args.as_of, dry_run=args.dry_run)
    if args.as_of is not None:
        parser.error("--as-of is for --model candidate only")
    rates = load_rates(BASELINE2_CSV)
    session_code = live_session_code()
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        as_of, scores = score_session(con, session_code, rates)
    out = LOCAL_SCORES / f"{args.model}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"model": args.model, "model_version": MODELS[args.model],
               "session_code": session_code, "as_of": as_of.isoformat(),
               "scores": [asdict(s) for s in scores]}  # fmt: skip
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n")
    tmp.replace(out)
    n_open = sum(s.status == "open" for s in scores)
    log.info("event=scored model=%s session_code=%s as_of=%s bills=%d open=%d path=%s",
             args.model, session_code, as_of, len(scores), n_open, out)  # fmt: skip
    return 0


# ---------------------------------------------------------------------------------------------
# The candidate (3.9): the staged model, scored as of the day History covers (D-50)


def candidate_fold():
    """Fitted on every session before the test session, with the weights the one-time test
    used (recency counted back from 2026), so the candidate is the model that test scored.
    Phase 7 refits through 2026 for v1.0."""
    from model.splits import Fold, load_splits

    splits = load_splits()
    years = tuple(range(splits.first_training_session, splits.test_session))
    return Fold(splits.test_session, years, "LIS")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def candidate_chain():
    """The fitted chain, from the cache when the training data, the configuration and the
    package versions are those it was fitted with; otherwise fitted and cached."""
    from model import evaluate as ev
    from model import explain as ex
    from model import train as tr

    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        frame = tr.load_frame(con)  # 2016-2025; refuses the test session
    fold = candidate_fold()
    key = {"data": tr.data_fingerprint(frame), "selected_sha256": _sha256(tr.SELECTED),
           "versions": ev.package_versions(),
           "code": {f: _sha256(REPO_ROOT / f) for f in CHAIN_CODE},
           "fold": [fold.target_year, list(fold.train_years)]}  # fmt: skip
    key_path, chain_path = CANDIDATE_DIR / "key.json", CANDIDATE_DIR / "chain.pkl"
    if chain_path.exists() and key_path.exists() and json.loads(key_path.read_text()) == key:
        log.info("event=candidate_cached path=%s", chain_path)
        return pickle.loads(chain_path.read_bytes()), key
    chain = ex.fit_chain(frame, fold, json.loads(tr.SELECTED.read_text()))
    CANDIDATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = chain_path.with_suffix(".tmp")
    tmp.write_bytes(pickle.dumps(chain))
    tmp.replace(chain_path)
    tr.write_atomic(key_path, json.dumps(key, indent=1, sort_keys=True) + "\n")
    log.info("event=candidate_fitted path=%s", chain_path)
    return chain, key


def build_live_warehouse(a: asof_rule.AsOf, db: Path = LIVE_DB) -> Path:
    """The warehouse as it stood at the end of the as-of day, assertions on (D-50)."""
    variables = {"asof_date": str(a.as_of), "history_cover_date": str(a.history_cover_date)}
    if not build_variant(db, variables, with_tests=True, exclude=FULL_HISTORY):
        raise RuntimeError(f"the as-of build failed; see {db.parent / (db.stem + '_dbt')}")
    return db


def live_bills(con: duckdb.DuckDBPyConnection, session_code: str) -> pl.DataFrame:
    """Every in-scope bill that existed by the as-of day (an event on or before it; the as-of
    build holds no later event), with its outcome as known then."""
    return con.sql(
        """
        SELECT b.bill_key, b.bill_number, o.terminal_class
        FROM dim_bill AS b JOIN label_bill_outcome AS o USING (bill_key)
        WHERE b.session_code = ? AND b.is_in_scope
          AND EXISTS (SELECT 1 FROM fact_bill_event AS e WHERE e.bill_key = b.bill_key)
        ORDER BY b.bill_number
        """,
        params=[session_code],
    ).pl()


def scoring_rows(frame: pl.DataFrame, as_of: date, day_1: date) -> pl.DataFrame:
    """One row per bill to score. Before day 1, a bill's latest forecast row (the spine samples
    the prefile period); from day 1, the as-of day's row only."""
    ordered = frame.sort("bill_key", "snapshot_date")
    latest = ordered.group_by("bill_key", maintain_order=True).last()
    return latest if as_of < day_1 else latest.filter(pl.col("snapshot_date") == as_of)


def stage_probabilities(chain, rows: pl.DataFrame) -> dict[int, np.ndarray]:
    """p_j per row for every stage model, calibrated and clipped as in the headline."""
    from model import calibrate as cal

    out = {}
    for j, spec in chain.stages.items():
        z = np.mean([cal.logit(m.predict(rows)) for m in spec["models"].values()], axis=0)
        out[j] = spec["cal"].apply(cal.sigmoid(z))
    return out


def headline(chain, rows: pl.DataFrame) -> np.ndarray:
    """P(enacted) per row: the product of the stage probabilities above the row's stage."""
    from model import calibrate as cal

    logits = {j: np.mean([cal.logit(m.predict(rows)) for m in spec["models"].values()], axis=0)
              for j, spec in chain.stages.items()}  # fmt: skip
    return chain.forecast(rows, logits)


def _manifests(root: Path) -> list[Path]:
    """Finished snapshots' manifests, oldest first (a .tmp folder is an unfinished write)."""
    return [m for m in sorted(root.glob("*/manifest.json")) if not m.parent.name.endswith(".tmp")]


def previous_snapshot(now: dt.datetime, as_of: date, root: Path = LIVE_SNAPSHOTS):
    """The snapshot to compare with: of the previous as-of day, the one generated nearest to
    24 hours before `now`. A day with no such snapshot (a missed night) gets no delta, rather
    than a two-day change labelled 24 hours. (dir, manifest) or None."""
    target = now - dt.timedelta(hours=24)
    best = None
    for m in _manifests(root):
        man = json.loads(m.read_text())
        t = dt.datetime.fromisoformat(man["generated_at_utc"].replace("Z", "+00:00"))
        if man["as_of"]["as_of"] != str(as_of - dt.timedelta(days=1)) or t >= now:
            continue
        gap = abs((t - target).total_seconds())
        if best is None or gap < best[0]:
            best = (gap, m.parent, man)
    return None if best is None else best[1:]


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True,
                          check=True).stdout.strip()  # fmt: skip


def input_hashes(session_code: str) -> dict[str, str]:
    """SHA-256 of the latest fetched copy of each LIS file of the live session."""
    latest: dict[str, dict] = {}
    for line in asof_rule.MANIFEST_JSONL.read_text().splitlines():
        r = json.loads(line)
        if r.get("session_code") != session_code or not r.get("sha256"):
            continue
        if r["file"] not in latest or r["fetched_at_utc"] > latest[r["file"]]["fetched_at_utc"]:
            latest[r["file"]] = r
    return {f: r["sha256"] for f, r in sorted(latest.items())}


def score_candidate(
    con: duckdb.DuckDBPyConnection, chain, session_code: str, a: asof_rule.AsOf
) -> tuple[list[dict], list[dict]]:
    """(rows of the snapshot, per-bill stage probabilities and drivers) for every bill."""
    from model import explain as ex
    from model import matrix as mx
    from model.splits import live_frame

    year = int(session_code[:4])
    day_1 = con.execute("SELECT day_1 FROM dim_session WHERE session_code = ?",
                        [session_code]).fetchone()[0]  # fmt: skip
    feats = [f.name for f in mx.active_features()]
    frame = mx.add_congestion(live_frame(con, year, a.as_of, feats))
    bills = live_bills(con, session_code)
    open_keys = bills.filter(pl.col("terminal_class") == "open")["bill_key"]
    frame = frame.filter(pl.col("bill_key").is_in(open_keys.implode()))
    rows = scoring_rows(frame, a.as_of, day_1)
    templates = ex.load_templates()
    explained = {e["bill_key"]: e for e in ex.explain_rows(chain, rows, templates)}
    stage_p = stage_probabilities(chain, rows)
    # The published number is the function the one-time test scored: each stage clipped, then
    # the product (explain's own P clips only the product; it is used for the effects only).
    p_law = headline(chain, rows) if rows.height else np.array([])
    traj_p = headline(chain, frame) if frame.height else np.array([])
    trajectory: dict[str, list] = {}
    for key, d, p in zip(frame["bill_key"], frame["snapshot_date"], traj_p, strict=True):
        trajectory.setdefault(key, []).append((d.isoformat(), float(p)))
    index = {k: i for i, k in enumerate(rows["bill_key"])}
    snapshot, details = [], []
    for b in bills.iter_rows(named=True):
        key, status = b["bill_key"], b["terminal_class"]
        rec = {"bill_key": key, "bill_number": b["bill_number"], "status": status,
               "current_stage": None, "p_law": None, "p1": None, "p2": None, "p3": None,
               "p4": None, "trajectory": []}  # fmt: skip
        if status == "open" and key not in index:
            rec["status"] = "past_deadline"  # open by the record, dead by rule (no row today)
        if key in index:
            i = index[key]
            stage = int(rows["current_stage"][i])
            e = explained[key]
            rec.update(current_stage=stage, p_law=float(p_law[i]),
                       trajectory=trajectory.get(key, []))  # fmt: skip
            for j in stage_p:
                rec[f"p{j}"] = float(stage_p[j][i]) if j > stage else None
            details.append({"bill_key": key, "features_as_of": e["snapshot_date"],
                            "current_stage": stage, "p_law": rec["p_law"],
                            "stage_probabilities": {f"p{j}": rec[f"p{j}"] for j in stage_p},
                            "up": [{"group": g, "effect": d, "text": t} for g, d, t in e["up"]],
                            "down": [{"group": g, "effect": d, "text": t}
                                     for g, d, t in e["down"]]})  # fmt: skip
        snapshot.append(rec)
    return snapshot, details


def _fmt(v) -> str:
    return "" if v is None else f"{v:.6f}" if isinstance(v, float) else str(v)


def write_candidate_snapshot(
    snapshot: list[dict],
    details: list[dict],
    meta: dict,
    now: dt.datetime,
    root: Path = LIVE_SNAPSHOTS,
) -> Path:
    """forecasts.csv.gz, stage_drivers.json and a manifest chained to the previous one, written
    to a temporary folder and renamed into place (never edited afterwards)."""
    prev = previous_snapshot(now, date.fromisoformat(meta["as_of"]["as_of"]), root)
    prev_p: dict[str, float] = {}
    if prev is not None:
        with gzip.open(prev[0] / "forecasts.csv.gz", "rt") as fh:
            prev_p = {r["bill_key"]: float(r["p_law"]) for r in csv.DictReader(fh) if r["p_law"]}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(SNAPSHOT_COLUMNS)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    for r in sorted(snapshot, key=lambda r: r["bill_key"]):
        delta = (r["p_law"] - prev_p[r["bill_key"]]
                 if r["p_law"] is not None and r["bill_key"] in prev_p else None)  # fmt: skip
        w.writerow([r["bill_key"], meta["model_version"], stamp, _fmt(r["current_stage"]),
                    *(_fmt(r[c]) for c in ("p_law", "p1", "p2", "p3", "p4")), r["status"],
                    _fmt(delta)])  # fmt: skip
    data = gzip.compress(buf.getvalue().encode(), mtime=0)
    manifests = _manifests(root)
    manifest = {**meta, "generated_at_utc": stamp, "n_rows": len(snapshot),
                "forecasts_sha256": hashlib.sha256(data).hexdigest(),
                "previous_manifest_sha256": _sha256(manifests[-1]) if manifests else None,
                "delta_24h_against": prev and prev[1]["generated_at_utc"]}  # fmt: skip
    name = now.strftime("%Y%m%dT%H%M%SZ") + ("_override" if meta["as_of"]["override"] else "")
    root.mkdir(parents=True, exist_ok=True)
    final = root / name
    tmp = root / (name + ".tmp")
    if final.exists():
        raise FileExistsError(f"{final} exists: a snapshot is never overwritten")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    (tmp / "forecasts.csv.gz").write_bytes(data)
    (tmp / "stage_drivers.json").write_text(json.dumps(details, indent=1, sort_keys=True) + "\n")
    (tmp / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    tmp.rename(final)
    return final


PREVIEW_NOTE = (
    "Preview: forecasts from the staged model, which is not live yet. A local dry run, as of "
    "{as_of}; the published forecasts are the baseline's."
)


def write_candidate_web(
    con,
    snapshot: list[dict],
    details: list[dict],
    session_code: str,
    model_version: str,
    as_of: date,
    now: dt.datetime,
    target: Path = LIVE_WEB,
    data_notice: str | None = None,
) -> None:
    """The web data tree for the candidate (contract v2), in data/_local, marked as a preview.

    A bill the scorer found past its deadline keeps status "past_deadline"; publish turns it
    into "awaiting official record" with the deadline that passed. A bill without a forecast
    gets its stage from its events (stage_as_of), as the baseline does.
    """
    from model import publish, reconcile
    from model import web_contract as wc

    stages = stage_as_of(con, session_code, as_of)
    by_key = {d["bill_key"]: d for d in details}
    scores = []
    for r in snapshot:
        d = by_key.get(r["bill_key"])
        s = {"bill_key": r["bill_key"], "status": r["status"],
             "current_stage": (r["current_stage"] if r["current_stage"] is not None
                               else stages.get(r["bill_key"], 0)),
             "p_law": r["p_law"], "trajectory": r["trajectory"]}  # fmt: skip
        if d is not None:
            s["forecast_as_of"] = d["features_as_of"]
            s["stage_probabilities"] = d["stage_probabilities"]
            s["drivers"] = {"up": d["up"], "down": d["down"]}
        scores.append(s)
    payload = {"model": "candidate", "session_code": session_code,
               "model_version": model_version, "as_of": as_of.isoformat(),
               "scores": scores}  # fmt: skip
    preview = wc.Preview(note=PREVIEW_NOTE.format(as_of=f"{as_of:%b} {as_of.day}, {as_of.year}"),
                         as_of=as_of)  # fmt: skip
    payloads = publish.build_payloads(con, payload, now, now, preview=preview,
                                      data_notice=data_notice)  # fmt: skip
    # The reconciliation compares the site with the snapshot this run writes next, value for
    # value as the snapshot file stores it (_fmt, 6 decimals).
    snap_p = {r["bill_key"].split(":", 1)[1]: _fmt(r["p_law"]) for r in snapshot}
    publish.write_tree(payloads, target, check=lambda staged: reconcile.check(staged, con, snap_p))


def run_candidate(override: date | None, dry_run: bool, now: dt.datetime | None = None) -> int:
    """The candidate dry run: as-of date, as-of build, scoring and the local outputs."""
    from model import evaluate as ev

    if not dry_run:
        raise ValueError("the candidate runs as a dry run only until the v1.0 freeze (Phase 7)")
    now = now or dt.datetime.now(dt.UTC).replace(microsecond=0)
    session_code = live_session_code()
    try:
        a = asof_rule.resolve(session_code, now, override=override, dry_run=dry_run,
                              bills_only=True)  # fmt: skip
    except asof_rule.AsOfError as e:
        log.error("event=refused reason=%s", e)
        return 2
    log.info("event=as_of %s", " ".join(f"{k}={v}" for k, v in a.to_json().items()))
    db = build_live_warehouse(a)
    if a.source == "bills":  # option B's last guard needs the built warehouse (D-58)
        with duckdb.connect(str(db), read_only=True) as con:
            try:
                asof_rule.check_bills_only(con, session_code)
            except asof_rule.AsOfError as e:
                log.error("event=refused reason=%s", e)
                return 2
    chain, key = candidate_chain()
    sha = _git("rev-parse", "HEAD")
    dirty = bool(_git("status", "--porcelain"))
    model_version = f"candidate-{sha[:7]}" + ("-dirty" if dirty else "")
    with duckdb.connect(str(db), read_only=True) as con:
        snapshot, details = score_candidate(con, chain, session_code, a)
        meta = {"model_version": model_version, "session_code": session_code,
                "as_of": a.to_json(), "publishable": False,  # no local run is published
                "dry_run": True, "git_sha": sha, "git_dirty": dirty,
                "inputs": {"lis_files": input_hashes(session_code),
                           "training_data": key["data"], "selected_config_sha256":
                           key["selected_sha256"]},
                "versions": ev.package_versions()}  # fmt: skip
        snaps, web = ((OVERRIDE_DIR / "snapshots", OVERRIDE_DIR / "web" / "data") if a.override
                      else (LIVE_SNAPSHOTS, LIVE_WEB))  # fmt: skip
        # The web tree first: it validates every payload, so a failure leaves no snapshot.
        from model import publish

        notice = publish.bills_only_notice() if a.source == "bills" else None
        write_candidate_web(con, snapshot, details, session_code, model_version, a.as_of, now, web,
                            data_notice=notice)  # fmt: skip
        out = write_candidate_snapshot(snapshot, details, meta, now, snaps)
    n_open = sum(r["p_law"] is not None for r in snapshot)
    log.info("event=candidate_scored as_of=%s override=%s bills=%d scored=%d "
             "snapshot=%s web=%s", a.as_of, a.override, len(snapshot), n_open, out,
             web)  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
