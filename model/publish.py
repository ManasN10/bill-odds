"""Publish the website's JSON from a scored run (D-51).

    uv run python -m model.publish --model baseline2

Reads the live scorer's output (`data/_local/scores/<model>.json`), the warehouse (titles,
patrons, committees, summaries, outcomes), the LIS fetch manifest (file ages) and the session
calendar, then writes:

- `web/public/data/` (gitignored, D-03): `meta.json`, `status.json`, `bills/index.json` and one
  `bills/{bill_number}.json` per bill. The whole tree is built in a temporary folder, validated,
  and then swapped in, so the site never reads a half-written mix of two runs.
- `data/_local/snapshots/<run>/`: the compact snapshot (D-09): `forecasts.csv.gz` plus a manifest
  with its SHA-256 and the previous manifest's hash. Local only; CI writes the real audit log
  from Phase 5 (invariant 5).

Every payload passes through its pydantic model and is then checked against the committed JSON
Schema in `contracts/web/`; any failure stops the publish before anything is swapped in
(invariant 9: fail loud, keep the last good data).

Display fields here (current titles, summaries, outcomes) are LIS current-state values. That is
fine for showing a bill; they never feed a forecast (invariant 1).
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
import shutil
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import jsonschema
import yaml

from ingest.build_warehouse import DB_PATH
from model import web_contract as wc
from model.baselines import training_years

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB_DATA = REPO_ROOT / "web" / "public" / "data"
LOCAL_SNAPSHOTS = REPO_ROOT / "data" / "_local" / "snapshots"
LOCAL_SCORES = REPO_ROOT / "data" / "_local" / "scores"
MANIFEST_JSONL = REPO_ROOT / "data" / "raw" / "_manifest.jsonl"
CONTRACTS_DIR = REPO_ROOT / "contracts" / "web"
CALENDAR_YAML = REPO_ROOT / "config" / "session_calendar.yaml"
SITE_YAML = REPO_ROOT / "config" / "site.yaml"
# LIS dates are Eastern calendar dates. The real zone, not a fixed UTC-5: from March to November
# (daylight time) a fixed offset would put the date change an hour late every night.
EASTERN = ZoneInfo("America/New_York")

CHAMBERS = {"H": "House", "S": "Senate"}
# Reader-facing names for the calendar keys in config/session_calendar.yaml.
CALENDAR_LABELS = {
    "prefiling_opens": "Prefiling opens",
    "carryover_action_deadline": "Last day to act on bills continued from 2026",
    "prefiling_ends": "Prefiling ends",
    "day_1": "Session opens",
    "bill_filing_deadline": "Bill filing deadline",
    "crossover": "Crossover",
    "committee_action_deadline": "Committee action deadline",
    "adjournment_sine_die": "Scheduled adjournment",
    "governor_action_deadline": "Governor's action deadline",
    "reconvened_session": "Reconvened session",
    "final_outcomes_settled": "Final outcomes settled",
    "laws_effective": "New laws take effect",
}
# Summary stages in legislative order; the "latest" summary is the furthest along.
SUMMARY_ORDER = {"introduced": 0, "passed_house": 1, "passed_senate": 1, "passed": 2}
PATRON_ROLES = ("chief_patron", "chief_co_patron", "co_patron")

log = logging.getLogger("model.publish")


def eastern_date(now: dt.datetime) -> dt.date:
    """Today's Eastern calendar date for a UTC time: the day upcoming hearings are counted from."""
    return now.astimezone(EASTERN).date()


# ---------------------------------------------------------------- reading
def bill_rows(con: duckdb.DuckDBPyConnection, session_code: str, as_of: dt.date) -> dict:
    """Per-bill display fields from the warehouse, keyed by bill_key."""
    rows = con.execute(
        """
        SELECT b.bill_key, b.bill_number, b.chamber_of_origin,
               coalesce(b.title_current, b.introduced_title),
               coalesce(b.introduced_title, b.title_current),
               m.person_name, m.party, b.is_carryover, coalesce(ev.last_date, b.introduction_date),
               o.resolution_date, o.resolution_reason, o.chapter_number, o.incorporated_into
        FROM dim_bill AS b
        JOIN label_bill_outcome AS o USING (bill_key)
        LEFT JOIN dim_member AS m
          ON m.session_code = b.session_code AND m.person_key = b.chief_patron_id
        LEFT JOIN (SELECT bill_key, max(event_date) AS last_date FROM fact_bill_event
                   WHERE session_code = ? AND event_date <= ? GROUP BY bill_key) AS ev
          USING (bill_key)
        WHERE b.session_code = ? AND b.is_in_scope
        """,
        [session_code, as_of, session_code],
    ).fetchall()
    keys = ("bill_number", "chamber", "title_short", "title_full", "patron_name", "patron_party",
            "is_carryover", "updated_at", "resolution_date", "resolution_reason",
            "chapter_number", "incorporated_into")  # fmt: skip
    return {r[0]: dict(zip(keys, r[1:], strict=True)) for r in rows}


def patrons(con: duckdb.DuckDBPyConnection, session_code: str) -> dict[str, list[wc.Patron]]:
    out: dict[str, list[wc.Patron]] = {}
    for key, name, party, role in con.execute(
        """
        SELECT p.bill_key, m.person_name, p.party, p.patron_role
        FROM fact_patron AS p
        JOIN dim_member AS m ON m.session_code = p.session_code AND m.person_key = p.person_key
        WHERE p.session_code = ? AND list_contains(?, p.patron_role)
        ORDER BY p.bill_key, p.patron_order
        """,
        [session_code, list(PATRON_ROLES)],
    ).fetchall():
        out.setdefault(key, []).append(wc.Patron(name=name, party=party, role=role))
    return out


def summaries(con: duckdb.DuckDBPyConnection, session_code: str) -> dict[str, wc.Summaries]:
    found: dict[str, dict[str, tuple[int, str]]] = {}
    for key, stage, text in con.execute(
        """SELECT bill_key, version_stage, summary_plain FROM fact_bill_version
           WHERE session_code = ? AND version_kind = 'summary' AND summary_plain IS NOT NULL
           ORDER BY bill_key, version_stage""",
        [session_code],
    ).fetchall():
        rank = SUMMARY_ORDER.get(stage, 3)
        d = found.setdefault(key, {})
        if stage == "introduced":
            d["introduced"] = (rank, text)
        if "latest" not in d or rank >= d["latest"][0]:
            d["latest"] = (rank, text)
    return {
        k: wc.Summaries(
            introduced=d.get("introduced", (0, None))[1], latest=d.get("latest", (0, None))[1]
        )
        for k, d in found.items()
    }


def current_committees(
    con: duckdb.DuckDBPyConnection, session_code: str, as_of: dt.date
) -> dict[str, wc.Committee]:
    """The committee holding each bill on `as_of`: an open stay whose deadline has not passed."""
    rows = con.execute(
        """
        SELECT s.bill_key, arg_max(c.committee_name, s.entry_seq), arg_max(c.chamber, s.entry_seq)
        FROM fact_committee_stay AS s
        JOIN dim_committee AS c USING (session_code, committee_family_key)
        WHERE s.session_code = ? AND s.entry_date <= ?
          AND (s.exit_date IS NULL OR s.exit_date > ?) AND s.stage_deadline >= ?
        GROUP BY s.bill_key
        """,
        [session_code, as_of, as_of, as_of],
    ).fetchall()
    return {k: wc.Committee(name=n, chamber=CHAMBERS[c]) for k, n, c in rows}


def next_hearings(
    con: duckdb.DuckDBPyConnection, session_code: str, today: dt.date
) -> dict[str, wc.Hearing]:
    rows = con.execute(
        """
        SELECT d.bill_key, min(d.meeting_date), arg_min(c.committee_name, d.meeting_date),
               arg_min(c.chamber, d.meeting_date)
        FROM fact_docket AS d
        JOIN dim_committee AS c USING (session_code, committee_family_key)
        WHERE d.session_code = ? AND d.meeting_date >= ?
        GROUP BY d.bill_key
        """,
        [session_code, today],
    ).fetchall()
    return {
        k: wc.Hearing(date=d, committee=wc.Committee(name=n, chamber=CHAMBERS[c]))
        for k, d, n, c in rows
    }


def lis_files(session_code: str, now: dt.datetime, path: Path = MANIFEST_JSONL) -> list[wc.LisFile]:
    """Freshness of each LIS data file for the session, from the fetch manifest.

    The latest fetch gives the HTTP status and when we last checked. Last-Modified comes from
    the latest fetch that recorded one: a 404 (a file LIS has not created yet) has none.
    Only LIS files count here (`source_era` lis_blob); LegiScan has its own cadence.
    """
    latest: dict[str, dict] = {}
    modified: dict[str, dt.datetime] = {}
    with path.open() as f:
        for line in f:
            r = json.loads(line)
            if r.get("session_code") != session_code or r.get("source_era") != "lis_blob":
                continue
            name = r["file"]
            seen = latest.get(name)
            if seen is None or r["fetched_at_utc"] >= seen["fetched_at_utc"]:
                latest[name] = r
            if r.get("last_modified"):
                m = parsedate_to_datetime(r["last_modified"])
                modified[name] = max(m, modified.get(name, m))
    out = []
    for name in sorted(latest):
        m = modified.get(name)
        out.append(
            wc.LisFile(
                file=name,
                http_status=int(latest[name]["status"]),
                last_modified_utc=m,
                last_checked_utc=dt.datetime.fromisoformat(latest[name]["fetched_at_utc"]),
                age_minutes=int((now - m).total_seconds() // 60) if m else None,
            )
        )
    return out


def calendar(session_code: str) -> list[wc.CalendarDate]:
    dates = yaml.safe_load(CALENDAR_YAML.read_text())["sessions"][session_code]["dates"]
    out = []
    for key, v in dates.items():
        day = v.get("date") or dt.datetime.fromisoformat(v["datetime"]).date()
        out.append(
            wc.CalendarDate(key=key, label=CALENDAR_LABELS[key], date=day, status=v["status"])
        )
    return sorted(out, key=lambda c: c.date)


# ---------------------------------------------------------------- building
def build_payloads(
    con: duckdb.DuckDBPyConnection,
    scores: dict,
    now: dt.datetime,
    run_started: dt.datetime,
) -> dict[str, wc.Contract]:
    """Every file of the site's data tree, as {relative path: model}."""
    session_code, model_version = scores["session_code"], scores["model_version"]
    as_of = dt.date.fromisoformat(scores["as_of"])
    info = bill_rows(con, session_code, as_of)
    pats = patrons(con, session_code)
    sums = summaries(con, session_code)
    comms = current_committees(con, session_code, as_of)
    hearings = next_hearings(con, session_code, eastern_date(now))

    payloads: dict[str, wc.Contract] = {}
    rows = []
    for s in scores["scores"]:
        b = info[s["bill_key"]]
        status, p = s["status"], s["p_law"]
        stage = 4 if status == "enacted" else s["current_stage"]
        row = wc.IndexRow(
            bill_number=b["bill_number"],
            title_short=b["title_short"],
            chamber=CHAMBERS[b["chamber"]],
            patron_name=b["patron_name"],
            patron_party=b["patron_party"],
            stage=stage,
            stage_label=wc.STAGE_LABELS[stage],
            p_law=p,
            tier=wc.tier(p) if p is not None else None,
            status=status,
            is_carryover=b["is_carryover"],
            updated_at=b["updated_at"],
        )
        rows.append(row)
        outcome = None
        if status != "open":
            outcome = wc.Outcome(
                status=status,
                date=b["resolution_date"],
                reason=b["resolution_reason"],
                chapter_number=b["chapter_number"],
                incorporated_into=b["incorporated_into"],
            )
        payloads[f"bills/{row.bill_number}.json"] = wc.BillDetail(
            **row.model_dump(),
            schema_version=wc.SCHEMA_VERSION,
            model_version=model_version,
            generated_at_utc=now,
            title_full=b["title_full"],
            lis_url=f"https://lis.virginia.gov/bill-details/{session_code}/{row.bill_number}",
            summaries=sums.get(s["bill_key"], wc.Summaries(introduced=None, latest=None)),
            patrons=pats.get(s["bill_key"], []),
            committee=comms.get(s["bill_key"]) if status == "open" else None,
            next_hearing=hearings.get(s["bill_key"]) if status == "open" else None,
            stage_probabilities=None,
            trajectory=[wc.TrajectoryPoint(date=d, p_law=v) for d, v in s["trajectory"]],
            drivers=[],
            outcome=outcome,
        )
    payloads["bills/index.json"] = wc.BillIndex(
        schema_version=wc.SCHEMA_VERSION,
        generated_at_utc=now,
        model_version=model_version,
        session_code=session_code,
        bills=rows,
    )
    counts = {k: sum(r.status == k for r in rows) for k in wc.Counts.model_fields if k != "bills"}
    site = yaml.safe_load(SITE_YAML.read_text())
    payloads["meta.json"] = wc.Meta(
        schema_version=wc.SCHEMA_VERSION,
        generated_at_utc=now,
        model_name=scores["model"],
        model_version=model_version,
        training_sessions=training_years(),
        session_code=session_code,
        session_year=int(session_code[:4]),
        data_through_date=as_of,
        calendar=calendar(session_code),
        counts=wc.Counts(bills=len(rows), **counts),
        site=wc.Site(
            name=site["site"]["name"],
            owner_name=site["site"]["owner_name"],
            contact_email=site["site"]["contact_email"],
        ),
        attribution=site["publish"]["attribution"],
        source_url=site["publish"]["source_url"],
    )
    payloads["status.json"] = wc.Status(
        schema_version=wc.SCHEMA_VERSION,
        generated_at_utc=now,
        run_started_at_utc=run_started,
        run_seconds=round((now - run_started).total_seconds(), 1),
        data_through_date=as_of,
        stale_after_minutes=int(site["publish"]["stale_after_minutes"]),
        lis_files=lis_files(session_code, now),
    )
    return payloads


def schema_name(rel_path: str) -> str:
    """Which contract a file of the tree follows."""
    fixed = {"meta.json": "meta", "status.json": "status", "bills/index.json": "bills_index"}
    return fixed.get(rel_path, "bill")


def validators() -> dict[str, jsonschema.Draft202012Validator]:
    """One validator per committed schema file in contracts/web/."""
    out = {}
    for path in sorted(CONTRACTS_DIR.glob("*.schema.json")):
        schema = json.loads(path.read_text())
        jsonschema.Draft202012Validator.check_schema(schema)
        out[path.name.removesuffix(".schema.json")] = jsonschema.Draft202012Validator(schema)
    return out


def serialize(model: wc.Contract) -> str:
    """Compact JSON (no indentation): ~3,000 bill files are served to readers' phones."""
    return model.model_dump_json() + "\n"


# ---------------------------------------------------------------- writing
def write_tree(payloads: dict[str, wc.Contract], target: Path = WEB_DATA) -> None:
    """Validate every file against its schema, write the tree beside the target, then swap."""
    checks = validators()
    staging = target.with_name(target.name + ".staging")
    if staging.exists():
        shutil.rmtree(staging)
    for rel, model in sorted(payloads.items()):
        text = serialize(model)
        # Second check, against the committed schema file (the first was the pydantic model).
        checks[schema_name(rel)].validate(json.loads(text))
        out = staging / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text)
    old = target.with_name(target.name + ".old")
    if old.exists():
        shutil.rmtree(old)
    if target.exists():
        target.rename(old)
    staging.rename(target)
    if old.exists():
        shutil.rmtree(old)


def write_snapshot(payloads: dict[str, wc.Contract], now: dt.datetime) -> Path:
    """The compact D-09 snapshot: one row per bill, gzipped, plus a hash-chained manifest."""
    index: wc.BillIndex = payloads["bills/index.json"]  # type: ignore[assignment]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["bill_number", "status", "stage", "p_law"])
    for r in sorted(index.bills, key=lambda r: r.bill_number):
        w.writerow([r.bill_number, r.status, r.stage, "" if r.p_law is None else f"{r.p_law:.6f}"])
    data = gzip.compress(buf.getvalue().encode(), mtime=0)  # mtime=0: same rows, same bytes
    previous = sorted(LOCAL_SNAPSHOTS.glob("*/manifest.json"))
    prev_hash = hashlib.sha256(previous[-1].read_bytes()).hexdigest() if previous else None
    run_dir = LOCAL_SNAPSHOTS / now.strftime("%Y%m%dT%H%M%SZ")
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "forecasts.csv.gz").write_bytes(data)
    manifest = {
        "generated_at_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model_version": index.model_version,
        "session_code": index.session_code,
        "n_bills": len(index.bills),
        "forecasts_sha256": hashlib.sha256(data).hexdigest(),
        "previous_manifest_sha256": prev_hash,
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    return run_dir


def main(argv: list[str] | None = None) -> int:
    run_started = dt.datetime.now(dt.UTC).replace(microsecond=0)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", default="baseline2")
    parser.add_argument(
        "--run-started-at", type=dt.datetime.fromisoformat, default=None,
        help="UTC start of the whole pipeline run (default: when this step started)",
    )  # fmt: skip
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    scores = json.loads((LOCAL_SCORES / f"{args.model}.json").read_text())
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        now = dt.datetime.now(dt.UTC).replace(microsecond=0)
        payloads = build_payloads(con, scores, now, args.run_started_at or run_started)
    write_tree(payloads)
    snap = write_snapshot(payloads, now)
    meta: wc.Meta = payloads["meta.json"]  # type: ignore[assignment]
    log.info(
        "event=published session_code=%s model_version=%s files=%d bills=%d open=%d "
        "web_data=%s snapshot=%s", meta.session_code, meta.model_version, len(payloads),
        meta.counts.bills, meta.counts.open, WEB_DATA, snap,
    )  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
