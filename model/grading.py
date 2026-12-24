"""Grade the published 2027 forecasts, as `docs/PREREGISTRATION.md` fixes it (D-10, D-18, D-61).

    python -m model.grading interim --audit-dir audit [--out data/_local/grading]
    python -m model.grading final   --audit-dir audit [--out data/_local/grading]

(`model/scorecard.py` is something else: it copies the committed backtest and 2026 numbers onto
the site.) This module reads only two things: the audit log's snapshots (what was published,
and when) and the official outcomes (`label_bill_outcome`, from the state's record). Nothing is
refitted and no forecast is recomputed; the baselines are the only numbers made here, from the
training sessions, as the pre-registration says.

How each rule of the pre-registration is implemented:
- **Which forecast (section 2).** A checkpoint is an as-of day. `at_filing` is each bill's first
  published forecast; `launch`, `crossover_eve` and `adjournment_eve` are fixed days from the
  calendar (the day before day 1, crossover and adjournment). The forecast is the last snapshot
  of that as-of day. If no snapshot was published for the day (the pipeline held, or a run was
  missed), the last snapshot before it stands (section 7). Only bills open in that snapshot,
  and still open on the checkpoint day by the official record, are graded.
- **Versions (section 6).** Each model version is graded on its own snapshots only, at the
  checkpoints that fall after its first snapshot. Versions are never pooled.
- **Unresolved bills.** A bill without an official outcome (awaiting the record) is left out
  of the grade and listed. A scorecard with any such bill is preliminary (section 9).
- **Metrics (section 3)** are the backtest's own code (`model/evaluate.py score_checkpoint`):
  Brier score with its decomposition, Brier skill against B1-B3, log loss, AUC, ECE, 10
  reliability bins with Wilson intervals, and 95% intervals from 1,000 bootstrap resamples of
  companion clusters, paired against the baselines. Rows are taken in bill-key order with the
  seed fixed per checkpoint, so the same snapshots always give the same intervals.
- **Success (section 5).** Criterion 1: Brier below B3's at every checkpoint, and at
  `at_filing` the paired 95% interval wholly below zero. Criterion 2: at every checkpoint
  separately, every bin with at least 50 bills within 5 points.
- **Secondary and descriptive views (section 2):** `policy_enacted`, excluding incorporated
  bills, carryovers only, and at `at_filing` the bills with and without a committee at their
  first forecast (D-61).
- **Interim (section 8):** P(clears first committee) and P(passes its chamber of origin) from
  the `at_filing` and `launch` forecasts, for the bills below that milestone then, graded once
  crossover has settled both.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
from pathlib import Path

import polars as pl

from model import evaluate as ev
from model import metrics
from pipeline import audit

log = logging.getLogger("model.grading")
CHECKPOINTS = ev.CHECKPOINTS
GRADED = ("staged", "B1", "B2", "B3")
CAL_MIN_BILLS = 50
CAL_MAX_GAP = 0.05
SESSION_YEAR = 2027
FLOATS = ("p_law", "p1", "p2", "p3", "p4")
KEEP = (
    "bill_key",
    "model_version",
    "as_of",
    "generated_at_utc",
    "status",
    "current_stage",
    *FLOATS,
)


# ---------------------------------------------------------------- what was published
def graded_manifest(m: dict) -> bool:
    """Only published forecasts of a frozen version are graded: a rehearsal or a local commit
    of the audit log (D-60) never becomes a phantom version on the scorecard."""
    from model.frozen import VERSION_RE

    return bool(m.get("publishable")) and bool(VERSION_RE.match(str(m.get("model_version", ""))))


def load_snapshots(audit_dir: Path) -> pl.DataFrame:
    """Every snapshot row of the audit log, after checking its hash chain."""
    audit.verify(audit_dir)
    rows = []
    for path in audit.manifests(audit_dir):
        m = json.loads(path.read_text())
        if not graded_manifest(m):
            log.info("event=manifest_skipped stamp=%s", m.get("generated_at_utc"))
            continue
        rows += [{k: r[k] for k in KEEP} for r in audit.read_snapshot(audit_dir, m)]
    if not rows:
        raise ValueError(f"{audit_dir} holds no snapshot")
    frame = pl.DataFrame(rows, schema=dict.fromkeys(KEEP, pl.String))

    def blank(c):
        return pl.when(pl.col(c) == "").then(None).otherwise(pl.col(c)).alias(c)

    return frame.with_columns(
        pl.col("as_of").str.to_date(),
        blank("current_stage").cast(pl.Int32),
        *[blank(c).cast(pl.Float64) for c in FLOATS],
    )


def day_last(snaps: pl.DataFrame) -> pl.DataFrame:
    """Each version's last snapshot of each as-of day."""
    last = snaps.group_by("model_version", "as_of").agg(pl.col("generated_at_utc").max())
    return snaps.join(last, on=["model_version", "as_of", "generated_at_utc"])


def checkpoint_forecasts(snaps: pl.DataFrame, checkpoint: str, day: dt.date | None) -> pl.DataFrame:
    """The graded forecast of each bill (per version) at one checkpoint, with `standing_from`,
    the as-of day of the snapshot that stands for it."""
    s = day_last(snaps).filter((pl.col("status") == "open") & pl.col("p_law").is_not_null())
    if checkpoint == "at_filing":
        first = (
            s.sort("bill_key", "as_of", "generated_at_utc")
            .group_by("bill_key", maintain_order=True)
            .first()
        )
        return first.with_columns(pl.col("as_of").alias("standing_from"))
    if day is None:  # a fixed checkpoint whose day is not known yet has no graded forecast
        return s.clear().with_columns(pl.col("as_of").alias("standing_from"))
    s = s.filter(pl.col("as_of") <= day)
    standing = s.group_by("model_version").agg(pl.col("as_of").max().alias("standing_from"))
    return s.join(standing, on="model_version").filter(pl.col("as_of") == pl.col("standing_from"))


def first_forecast_days(snaps: pl.DataFrame) -> pl.DataFrame:
    """Each bill's first as-of day with a published forecast, by any version."""
    s = snaps.filter((pl.col("status") == "open") & pl.col("p_law").is_not_null())
    return s.group_by("bill_key").agg(pl.col("as_of").min().alias("first_any"))


def graded_forecasts(
    snaps: pl.DataFrame, version: str, checkpoint: str, day: dt.date | None
) -> pl.DataFrame:
    """One version's graded forecasts at a checkpoint. At filing, a later version is graded only
    on bills whose first forecast by any version came on or after its release: a bill filed
    before then was first forecast by the earlier version, and its later forecast is better
    informed and conditioned on the bill's survival (pre-registration section 6)."""
    v = snaps.filter(pl.col("model_version") == version)
    fc = checkpoint_forecasts(v, checkpoint, day)
    if checkpoint != "at_filing":
        return fc
    released = v["as_of"].min()
    new = first_forecast_days(snaps).filter(pl.col("first_any") >= released)
    return fc.join(new.select("bill_key"), on="bill_key", how="semi")


def open_on(t: pl.DataFrame, day: dt.date | None) -> pl.DataFrame:
    """Still open on the checkpoint day by the official record (matters when an earlier
    snapshot stands for a held day)."""
    if day is None:
        return t
    return t.filter(pl.col("resolution_date").is_null() | (pl.col("resolution_date") > day))


# ---------------------------------------------------------------- grading
def grade_table(
    fc: pl.DataFrame,
    outcomes: pl.DataFrame,
    baselines: pl.DataFrame,
    checkpoint: str,
    day: dt.date | None,
) -> tuple[pl.DataFrame, list[str]]:
    """Graded rows (forecast, outcome, baselines) and the bills left out as unresolved."""
    t = open_on(fc.join(outcomes, on="bill_key", how="left"), day)
    unresolved = sorted(t.filter(pl.col("enacted").is_null())["bill_key"].to_list())
    t = t.filter(pl.col("enacted").is_not_null())
    b = baselines.filter(pl.col("checkpoint") == checkpoint).drop("checkpoint")
    n = t.height
    t = t.join(b, on=["bill_key", "model_version"], how="left")
    if t.height != n:
        raise ValueError(f"{checkpoint}: more than one baseline row for a graded forecast")
    missing = t.filter(pl.col("p_B3").is_null())["bill_key"].to_list()
    if missing:
        raise ValueError(f"{checkpoint}: no baseline forecast for {missing[:5]}")
    return t.rename({"p_law": "p_staged"}), unresolved


def score(table: pl.DataFrame, seed: int, order: list[str] | None = None) -> dict:
    """The backtest's scoring on the graded rows, in bill-key order (or `order`)."""
    if order is None:
        table = table.sort("bill_key")
    else:
        rank = pl.DataFrame({"bill_key": order, "_rank": range(len(order))})
        table = table.join(rank, on="bill_key").sort("_rank").drop("_rank")
    out, _ = ev.score_checkpoint(table, seed, models=GRADED)
    return out


def criteria(by_checkpoint: dict[str, dict]) -> dict:
    """The two success criteria of section 5, with what failed."""
    c1, c2 = {}, {}
    for c, s in by_checkpoint.items():
        m, b3 = s["models"]["staged"], s["models"]["B3"]
        ok = m["brier"] < b3["brier"]
        if c == "at_filing":
            ok = ok and m["brier_minus_B3_ci"][1] < 0
        c1[c] = {
            "met": ok,
            "brier": m["brier"],
            "brier_B3": b3["brier"],
            "difference_ci": m["brier_minus_B3_ci"],
        }
        off = [
            b
            for b in m["reliability"]
            if b["n"] >= CAL_MIN_BILLS and abs(b["mean_p"] - b["observed"]) > CAL_MAX_GAP
        ]
        c2[c] = {"met": not off, "bins_off": off}
    met = all(v["met"] for v in c1.values()) and all(v["met"] for v in c2.values())
    return {"criterion_1_beats_b3": c1, "criterion_2_calibrated": c2, "success": met}


def views(t: pl.DataFrame, checkpoint: str) -> list[dict]:
    """Secondary and descriptive views: point scores of the forecast and B3, with counts."""
    parts = {
        "policy_enacted": (t.filter(pl.col("policy_enacted").is_not_null()), "policy_enacted"),
        "excluding_incorporated": (t.filter(pl.col("terminal_class") != "incorporated"), "enacted"),
        "carryovers_only": (t.filter(pl.col("is_carryover")), "enacted"),
    }
    if checkpoint == "at_filing":
        has = pl.col("has_committee_at_first")
        parts["with_committee_at_first_forecast"] = (t.filter(has.eq(True)), "enacted")
        parts["without_committee_at_first_forecast"] = (t.filter(has.eq(False)), "enacted")
    out = []
    for view, (part, target) in parts.items():
        row = {"view": view, "checkpoint": checkpoint, "n_bills": part.height}
        if part.height:
            y = part[target].to_numpy().astype(float)
            for m in ("staged", "B3"):
                p = part[f"p_{m}"].to_numpy()
                row[m] = {"brier": metrics.brier(p, y), "log_loss": metrics.log_loss(p, y)}
        out.append(row)
    return out


PARTY_GROUPS = ("patron_party", "patron_is_majority")


def by_party(t: pl.DataFrame, checkpoint: str) -> list[dict]:
    """The neutrality check (pre-registration section 3): calibration in the large (mean
    forecast minus observed rate) by patron party and by majority status, the forecast next to
    B3, with a gap over 5 points flagged. The groups are the bill's own on its forecast row."""
    out = []
    for g in PARTY_GROUPS:
        if g not in t.columns:
            continue
        agg = t.group_by(g).agg(
            pl.len().alias("n_bills"),
            pl.col("enacted").mean().alias("observed"),
            (pl.col("p_staged").mean() - pl.col("enacted").mean()).alias("citl_staged"),
            (pl.col("p_B3").mean() - pl.col("enacted").mean()).alias("citl_B3"),
        )
        for row in agg.sort(g, nulls_last=True).iter_rows(named=True):
            out.append(
                {
                    "checkpoint": checkpoint,
                    "group": g,
                    "value": str(row[g]),
                    "n_bills": row["n_bills"],
                    "observed": row["observed"],
                    "citl_staged": row["citl_staged"],
                    "citl_B3": row["citl_B3"],
                    "flag": abs(row["citl_staged"]) > ev.CITL_FLAG,
                }
            )
    return out


def final(
    snaps: pl.DataFrame,
    outcomes: pl.DataFrame,
    baselines: pl.DataFrame,
    days: dict[str, dt.date],
    *,
    year: int = SESSION_YEAR,
    orders: dict[str, list[str]] | None = None,
) -> dict:
    """The scorecard of P(enacted), per model version."""
    result = {"versions": {}, "preliminary": False}
    for version in sorted(snaps["model_version"].unique()):
        v = snaps.filter(pl.col("model_version") == version)
        released = v["as_of"].min()
        by_checkpoint, unresolved, side, held, party = {}, {}, [], {}, []
        for k, c in enumerate(CHECKPOINTS):
            day = days.get(c)
            if day is not None and day < released:
                continue  # a version is graded only after its release (D-18)
            fc = graded_forecasts(snaps, version, c, day)
            t, unresolved[c] = grade_table(fc, outcomes, baselines, c, day)
            if t.height == 0:
                continue
            by_checkpoint[c] = score(t, ev.checkpoint_seed(year, k), (orders or {}).get(c))
            if day is not None:
                held[c] = sorted({str(d) for d in t["standing_from"].unique() if d != day})
            side += views(t, c)
            party += by_party(t, c)
        complete = len(by_checkpoint) == len(CHECKPOINTS)
        result["versions"][version] = {
            "released_as_of": str(released),
            "checkpoints": by_checkpoint,
            "criteria": criteria(by_checkpoint) if complete else None,
            "standing_for_held_days": held,
            "unresolved": unresolved,
            "views": side,
            "by_party": party,
        }
        result["preliminary"] |= any(unresolved.values())
    return result


def interim(
    snaps: pl.DataFrame,
    outcomes: pl.DataFrame,
    days: dict[str, dt.date],
    *,
    year: int = SESSION_YEAR,
) -> list[dict]:
    """P(clears first committee) and P(passes its chamber of origin), from the `at_filing` and
    `launch` forecasts of the bills below that milestone, against the stage each reached. The
    snapshot's p1, p2 are conditional (p2: passes once reported), so P(M2) is their product over
    the stages not yet reached, as in the backtest's stage-level scores."""
    out = []
    for version in sorted(snaps["model_version"].unique()):
        for k, c in enumerate(("at_filing", "launch")):
            fc = graded_forecasts(snaps, version, c, days.get(c))
            t = open_on(fc.join(outcomes, on="bill_key", how="left"), days.get(c))
            for milestone in (1, 2):
                part = t.filter(
                    (pl.col("current_stage") < milestone) & pl.col("stage_reached").is_not_null()
                )
                prod = pl.lit(1.0)
                for j in range(1, milestone + 1):
                    use = pl.when(pl.col("current_stage") < j).then(pl.col(f"p{j}"))
                    prod = prod * use.otherwise(1.0)
                part = part.with_columns(prod.alias("p_m")).sort("bill_key")
                if part.height == 0:
                    continue
                y = (part["stage_reached"] >= milestone).cast(pl.Float64).to_numpy()
                p = part["p_m"].to_numpy()
                idx = ev._boot_indices(
                    part["cluster"].to_numpy(), ev.checkpoint_seed(year, 10 + 2 * k + milestone)
                )
                row = {
                    "model_version": version,
                    "checkpoint": c,
                    "milestone": f"M{milestone}",
                    "n_bills": part.height,
                    "base_rate": float(y.mean()),
                    "brier": metrics.brier(p, y),
                    "log_loss": metrics.log_loss(p, y),
                    "auc": metrics.auc(p, y),
                    "ece": metrics.ece(p, y),
                }
                for name, f in ev.BOOT.items():
                    row[f"{name}_ci"] = ev._ci(f(p, y, idx))
                out.append(row)
    return out


# ---------------------------------------------------------------- the live inputs
def official_outcomes(
    con, session_code: str, through: dt.date, bronze_bills: Path, first_bills_sha: dict[str, str]
) -> pl.DataFrame:
    """Outcomes from the state's record: enacted (null while open), the secondary targets, the
    stage reached by `through`, the companion cluster, and whether the Bills.csv version each
    bill's first forecast used showed a committee (D-61).

    A bill both chambers passed whose governor's deadline went by with no record is not graded
    either (null, so the grade is preliminary): the label calls it failed at the deadline, but
    a bill the governor does not act on becomes law without a signature, and the site shows it
    as awaiting the record (D-56). Graded as 0, it would have scored the most likely bills of
    the session as misses (the launch audit, D-67). No bill of 2016-2026 is in that state."""
    import duckdb

    frame = con.sql(
        """SELECT o.bill_key, o.terminal_class, o.is_carryover, o.resolution_date,
                  CASE WHEN o.terminal_class = 'open' OR awaiting THEN NULL ELSE o.enacted END
                      AS enacted,
                  CASE WHEN awaiting THEN NULL ELSE o.policy_enacted END AS policy_enacted,
                  coalesce(b.companion_group_id, b.bill_key) AS cluster,
                  coalesce(max(CASE e.milestone WHEN 'M1' THEN 1 WHEN 'M2' THEN 2 WHEN 'M3'
                               THEN 3 WHEN 'M4' THEN 4 END), 0) AS stage_reached
           FROM (SELECT *, coalesce(resolution_reason = 'deadline_passed'
                                    AND death_stage = 'governor', false) AS awaiting
                 FROM label_bill_outcome) o
           JOIN dim_bill b USING (bill_key)
           LEFT JOIN fact_bill_event e ON e.bill_key = o.bill_key AND e.event_date <= ?
           WHERE o.session_code = ?
           GROUP BY ALL""",
        params=[through, session_code],
    ).pl()
    parts = bronze_bills / f"session_code={session_code}"
    committee: dict[str, bool | None] = {}
    if first_bills_sha and any(parts.glob("*.parquet")):
        rows = duckdb.sql(
            f"""SELECT trim(bill_id), source_sha256,
                       nullif(trim(CAST(last_house_committee_id AS VARCHAR)), '') IS NOT NULL
                       OR nullif(trim(CAST(last_senate_committee_id AS VARCHAR)), '') IS NOT NULL
                FROM read_parquet('{parts}/*.parquet')"""
        ).fetchall()
        by = {(b, sha): has for b, sha, has in rows}
        committee = {k: by.get((k.split(":", 1)[1], sha)) for k, sha in first_bills_sha.items()}
    col = pl.col("bill_key").replace_strict(committee, default=None, return_dtype=pl.Boolean)
    return frame.with_columns(col.alias("has_committee_at_first"))


def first_bills_versions(audit_dir: Path, snaps: pl.DataFrame) -> dict[str, str]:
    """bill_key -> the Bills.csv version (hash) its first forecast used, from the manifests."""
    by_stamp = {}
    for path in audit.manifests(audit_dir):
        m = json.loads(path.read_text())
        by_stamp[m["generated_at_utc"]] = m.get("inputs", {}).get("lis_files", {}).get("Bills")
    first = checkpoint_forecasts(snaps, "at_filing", None)
    pairs = first.select("bill_key", "generated_at_utc").iter_rows()
    return {k: by_stamp[g] for k, g in pairs if by_stamp.get(g)}


def checkpoint_days(dates: dict[str, dt.date]) -> dict[str, dt.date]:
    """The fixed checkpoint days from the calendar as it stands (D-17: official after Jan 13)."""
    one = dt.timedelta(days=1)
    return {
        "launch": dates["day_1"] - one,
        "crossover_eve": dates["crossover"] - one,
        "adjournment_eve": dates["adjournment_sine_die"] - one,
    }


def live_baselines(
    con, snaps: pl.DataFrame, days: dict[str, dt.date], year: int = SESSION_YEAR
) -> pl.DataFrame:
    """B1-B3 at each checkpoint for each version's graded bills, fitted on the production
    training sessions (the frozen model's, D-18), with the bill's party groups.

    Each baseline is applied to the row its forecast used: the bill's latest row on or before the
    snapshot's as-of day (before day 1 the spine is weekly), read as live scoring reads it
    (`splits.live_frame`), with the stage the snapshot published. The full build's stage can be
    later than the published one when an action dated on or before the day was recorded after
    that day's run; B3 must condition on what the forecast knew. The other cells (session
    length, patron's majority and governor's party, government) are fixed for the session."""
    from model import baselines, splits

    train = splits.production_frame(con, baselines.FEATURES)
    cols = sorted(set(baselines.FEATURES) | set(PARTY_GROUPS))
    parts = []
    for version in sorted(snaps["model_version"].unique()):
        for c in CHECKPOINTS:
            fc = graded_forecasts(snaps, version, c, days.get(c))
            for day in sorted(fc["as_of"].unique()):
                published = fc.filter(pl.col("as_of") == day).select(
                    "bill_key", pl.col("current_stage").alias("_published_stage")
                )
                rows = (
                    splits.live_frame(con, year, day, cols)
                    .sort("bill_key", "snapshot_date")
                    .group_by("bill_key", maintain_order=True)
                    .last()
                    .join(published, on="bill_key", how="inner")
                )
                rows = rows.with_columns(
                    pl.col("_published_stage").cast(rows["current_stage"].dtype)
                    .alias("current_stage")
                ).drop("_published_stage")  # fmt: skip
                out = rows.select("bill_key", *PARTY_GROUPS)
                for b in baselines.BASELINES:
                    p = baselines.predict(b, train, rows, c)["p"]
                    out = out.with_columns(p.alias(f"p_{b.name}"))
                parts.append(
                    out.with_columns(
                        pl.lit(c).alias("checkpoint"), pl.lit(version).alias("model_version")
                    )
                )
    return pl.concat(parts) if parts else pl.DataFrame()


def write(out: Path, name: str, result) -> None:
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / f".{name}.json.tmp"
    tmp.write_text(json.dumps(result, indent=1, sort_keys=True, default=str) + "\n")
    tmp.replace(out / f"{name}.json")


def history_cover(session_code: str) -> dt.date:
    """The last day the loaded History.csv covers (`asof.covered_date`, the same rule as the
    pipeline's as-of day)."""
    from model import asof as asof_rule

    complete_hour, _ = asof_rule.freshness_config()
    sha = asof_rule.loaded_history_sha(session_code)
    return asof_rule.covered_date(asof_rule.history_last_modified(session_code, sha), complete_hour)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="model.grading", description=__doc__.splitlines()[0])
    ap.add_argument("kind", choices=("interim", "final"))
    ap.add_argument("--audit-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path("data/_local/grading"))
    ap.add_argument("--db", type=Path, default=None, help="the warehouse (default: the main one)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    import duckdb

    from ingest.build_warehouse import DB_PATH
    from model import asof as asof_rule
    from model.score_live import live_session_code

    session = live_session_code()
    dates = asof_rule.calendar_dates(session)
    days = checkpoint_days(dates)
    today = dt.datetime.now(asof_rule.EASTERN).date()
    cover = history_cover(session)
    if args.kind == "interim" and cover <= dates["crossover"]:
        # The interim grade counts the stage each bill reached by crossover; until History
        # covers the day after it, crossover-day floor passages may be missing (false 0s).
        log.error("event=too_early history_covers=%s crossover=%s", cover, dates["crossover"])
        return 2
    snaps = load_snapshots(args.audit_dir)
    with duckdb.connect(str(args.db or DB_PATH), read_only=True) as con:
        # Outcomes only through the day the official history covers: a bill decided after it
        # stays unresolved, and the scorecard says it is preliminary.
        through = dates["crossover"] if args.kind == "interim" else min(today, cover)
        firsts = first_bills_versions(args.audit_dir, snaps)
        outcomes = official_outcomes(con, session, through, asof_rule.BRONZE_BILLS, firsts)
        if args.kind == "interim":
            write(args.out, "interim", interim(snaps, outcomes, days))
            return 0
        base = live_baselines(con, snaps, days)
    write(args.out, "final", final(snaps, outcomes, base, days))
    return 0


if __name__ == "__main__":
    sys.exit(main())
