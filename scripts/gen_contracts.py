"""Generate the LIS data contracts from the files Phase 0 downloaded, once; then they are frozen.

For every (era, file) in scope it reads the real Phase 0 copies (data/raw/blob/, data/raw/legacy/)
through the Phase 1 parser and writes ingest/contracts/<era>/<file>.yaml with:

* the observed header (column order kept for readability; matching ignores order and case);
* each column's bronze name (snake_case) and type: `date` or `datetime` where docs/recon/schemas
  found dates, `flag` for the Y/N-style columns listed below, `string` otherwise;
* `nullable: false` for columns that were never blank in any in-scope session;
* accepted values for flag columns, exactly as observed;
* the first candidate primary key that is unique in every in-scope session;
* which documented quote repairs the file needs (tried only when the strict parse fails);
* row-count bounds: closed sessions must reach half their smallest observed count; the live
  session must not shrink by more than 1% between pulls for the files that only ever grow.

Existing contracts are never overwritten (they are frozen); pass --force to regenerate one on
purpose, and record why in docs/DECISIONS.md.

Usage:
    uv run python scripts/gen_contracts.py            # write missing contracts
    uv run python scripts/gen_contracts.py --check    # print what would be written
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ingest.fetch import REPAIRS, ParseError, parse_csv  # noqa: E402
from ingest.sources import (  # noqa: E402
    BLOB_FILES,
    LEGACY_FILES,
    LIS_SESSIONS,
    OPTIONAL_LIVE_FILES,
    Era,
    live_session,
)
from ingest.validate import vote_pairs_to_rows  # noqa: E402

PHASE0_RAW = ROOT / "data" / "raw"
SCHEMAS = ROOT / "docs" / "recon" / "schemas"
OUT = ROOT / "ingest" / "contracts"

FLAG_COLUMNS = {
    "Bills": [
        "Emergency",
        "Passed_house",
        "Passed_senate",
        "Passed",
        "Failed",
        "Carried_over",
        "Approved",
        "Vetoed",
    ],
    "Members": ["MBR_HOU"],
    "Committees": ["CHAMBER"],
    "SubCommitteeMembers": ["CHAMBER"],
    "VoteStatements": ["Recorded_Vote"],
    "Vote": ["Vote"],
}

# Candidate keys, tried in order; the first unique in every in-scope session wins.
# History has no natural key (RECON "Data quality"; D-22): events are keyed by file order later.
KEY_CANDIDATES = {
    "Bills": [["Bill_id"]],
    "History": [],
    "Vote": [["Vote_id", "Member_id"], ["Line_number", "Member_position"]],
    # New era: one member can be listed twice on a bill, e.g. "1 - Chief Patron" and "4 - Offered".
    "Sponsors": [["BILL_NUMBER", "MEMBER_ID"], ["BILL_NUMBER", "MEMBER_ID", "PATRON_TYPE"]],
    "Members": [["MBR_MBRNO"]],
    "Committees": [["COM_COMNO"]],
    "CommitteeMembers": [["CMB_COMNO", "CMB_MBRNO"]],
    "SubCommitteeMembers": [
        ["COMMITTEE_NUMBER", "SUBCOMMITTEE_NUMBER", "MEMBER_NUMBER"],
        ["COMMITTE_NUMBER", "SUBCOMMITTEE_NUMBER", "MEMBER_NUMBER"],
    ],
    # New era: one statement id can have several PDF versions (HST_URL).
    "FiscalImpactStatements": [["HST_REFID"], ["HST_BILNO", "HST_REFID", "HST_URL"]],
    "Summaries": [["SUMMARY_DOCID"], ["SUM_BILNO", "SUMMARY_DOCID"]],
    "Amendments": [["TXT_DOCID"], ["BILL_NUMBER", "TXT_DOCID"]],
    "Section": [["Bill_Number"]],
}

# Columns LIS exported as error text in every row of the in-scope files. They get no value
# checks (freezing the error text as "accepted" would be wrong), and the reason goes in the notes.
KNOWN_CORRUPT = {
    (Era.LIS_LEGACY, "VoteStatements"): {
        "columns": ["Legislator_ID", "Recorded_Vote"],
        "reason": (
            "In 20231 and 20241 every row of Legislator_ID and Recorded_Vote holds SQL Server "
            "error text instead of a member id and a vote. Vote_Statement is intact: a sentence "
            "naming the member, the vote recorded and the vote intended. Bronze keeps the text "
            "as written; Phase 2 must take the member and vote from Vote_Statement."
        ),
    }
}

# Files whose row count only grows during a session; a >1% drop between pulls is a broken export.
GROWING_FILES = {"Bills", "History", "Vote", "Sponsors", "Summaries", "Amendments"}

# A documented spelling fix between eras: the legacy header misspells COMMITTEE.
RENAMES = {"COMMITTE_NUMBER": "committee_number"}

TABLE_NAMES = {
    "FiscalImpactStatements": "fiscal_impact_statements",
    "CiBillSubjects": "ci_bill_subjects",
    "CiParentChildSubjects": "ci_parent_child_subjects",
}


def snake(name: str) -> str:
    if name in RENAMES:
        return RENAMES[name]
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    return re.sub(r"_+", "_", s).lower()


def phase0_file(era: Era, session_code: str, file: str) -> Path | None:
    folder = PHASE0_RAW / ("blob" if era is Era.LIS_BLOB else "legacy") / session_code
    served = (BLOB_FILES if era is Era.LIS_BLOB else LEGACY_FILES)[file]
    if not folder.exists():
        return None
    for f in folder.iterdir():  # match case-insensitively: Phase 0 kept the served spelling
        if f.name.lower() == served.lower():
            return f
    return None


def parse_any(raw: bytes, has_header: bool) -> tuple[object, list[str]]:
    """Strict parse; if it fails, retry with each documented repair and report which one worked."""
    try:
        return parse_csv(raw, has_header=has_header), []
    except ParseError:
        pass
    for name in REPAIRS:
        try:
            parsed = parse_csv(raw, has_header=has_header, repairs=[name])
            if parsed.repairs.get(name):
                return parsed, [name]
        except ParseError:
            continue
    raise ParseError("no documented repair makes this file parse")


def recon_date_columns(era: Era, file: str, sessions: list[str]) -> dict[str, str]:
    """Date columns from the Phase 0 profile: name -> 'date' or 'datetime' (ISO with time)."""
    folder = "new" if era is Era.LIS_BLOB else "legacy"
    path = SCHEMAS / folder / f"{file}.json"
    if not path.exists():
        return {}
    prof = json.loads(path.read_text())["by_session"]
    out: dict[str, str] = {}
    for s in sessions:
        for col, info in prof.get(s, {}).get("date_columns", {}).items():
            shapes = info.get("shapes", {})
            out[col] = "datetime" if any("T" in sh for sh in shapes) else "date"
    return out


def iso_date_override(
    era: Era, file: str, sessions: list[str], dates: dict[str, str]
) -> str | None:
    """A file-level date format when the file's plain dates are ISO rather than the era default.

    Legacy VoteStatements writes `Vote_Date` as `2023-02-22` while every other legacy date is
    `MM/DD/YY` (found by the Phase 1 backfill). The shape Phase 0 recorded decides, per file.
    """
    folder = "new" if era is Era.LIS_BLOB else "legacy"
    prof = json.loads((SCHEMAS / folder / f"{file}.json").read_text())["by_session"]
    shapes = {
        sh
        for s in sessions
        for col, info in prof.get(s, {}).get("date_columns", {}).items()
        if dates.get(col) == "date"
        for sh in info.get("shapes", {})
    }
    if shapes and all(re.fullmatch(r"9{4}-9{2}-9{2}", sh) for sh in shapes):
        return "%Y-%m-%d"
    if any(re.fullmatch(r"9{4}-9{2}-9{2}", sh) for sh in shapes):
        raise SystemExit(f"{era}/{file}: mixes ISO and era-format dates: {sorted(shapes)}")
    return None


def build(era: Era, file: str) -> dict | None:
    sessions = [s for s, e in LIS_SESSIONS.items() if e is era]
    tables: dict[str, tuple[list[str], list[list[str]]]] = {}
    repairs: set[str] = set()
    for s in sessions:
        path = phase0_file(era, s, file)
        if path is None:
            continue
        raw = path.read_bytes()
        if file == "Vote":
            parsed, used = parse_any(raw, has_header=False)
            header, rows = vote_pairs_to_rows(parsed)
        else:
            parsed, used = parse_any(raw, has_header=True)
            header, rows = parsed.header, parsed.rows
        repairs.update(used)
        tables[s] = (header, rows)
    if not tables:
        return None

    headers = {tuple(h) for h, _ in tables.values()}
    if len(headers) > 1:
        raise SystemExit(f"{era}/{file}: header differs between sessions: {headers}")
    header = list(next(iter(headers)))
    dates = recon_date_columns(era, file, list(tables))
    corrupt = KNOWN_CORRUPT.get((era, file), {"columns": [], "reason": ""})
    flags = [f for f in FLAG_COLUMNS.get(file, []) if f not in corrupt["columns"]]

    columns = []
    accepted: dict[str, list[str]] = {}
    for i, col in enumerate(header):
        ever_null = any(not r[i].strip() for _, rows in tables.values() for r in rows)
        ctype = dates.get(col) or ("flag" if col in flags else "string")
        columns.append(
            {"name": col, "rename": snake(col), "type": ctype, "nullable": bool(ever_null)}
        )
        if col in flags:
            accepted[col] = sorted(
                {r[i].strip() for _, rows in tables.values() for r in rows if r[i].strip()}
            )
            # A flag is a short code (Y, N, H, S, ...). Anything longer is a defect to look at,
            # never something to freeze as "accepted".
            long_values = [v for v in accepted[col] if len(v) > 3]
            if long_values:
                raise SystemExit(f"{era}/{file}: flag {col} has non-code values {long_values[:3]}")

    pk: list[str] = []
    for cand in KEY_CANDIDATES.get(file, [header]):
        if not all(c in header for c in cand):
            continue
        ix = [header.index(c) for c in cand]
        if all(
            len({tuple(r[i].strip() for i in ix) for r in rows}) == len(rows)
            for _, rows in tables.values()
        ):
            pk = cand
            break

    live = live_session()
    closed_counts = defaultdict(list)
    for s, (_, rows) in tables.items():
        if s != live:
            closed_counts[s[4]].append(len(rows))
    row_count = {
        "min_rows": {t: math.floor(min(v) * 0.5) for t, v in closed_counts.items()},
        "min_rows_live": 0 if (file in OPTIONAL_LIVE_FILES or live not in tables) else 1,
        "max_shrink_fraction": 0.01 if file in GROWING_FILES else None,
    }
    observed = {s: len(rows) for s, (_, rows) in tables.items()}
    return {
        "era": era.value,
        "file": file,
        "table": TABLE_NAMES.get(file, snake(file)),
        "layout": "vote_pairs" if file == "Vote" else "header",
        "repairs": sorted(repairs),
        "columns": columns,
        "primary_key": pk,
        "accepted_values": accepted,
        "date_format": iso_date_override(era, file, list(tables), dates) if dates else None,
        "row_count": row_count,
        "notes": f"Observed rows per session in Phase 0: {observed}."
        + (
            f" Known corrupt columns {corrupt['columns']}: {corrupt['reason']}"
            if corrupt["reason"]
            else ""
        ),
    }


# --- LegiScan (JSON) ------------------------------------------------------------------------------

LEGISCAN_PROFILE = ROOT / "docs" / "recon" / "legiscan_profile.json"
LEGISCAN_OBJECTS = {
    # contract name -> (ZIP folder, top-level JSON key, profile key, nested lists to check)
    "bill": (
        "bill",
        "bill",
        "bill",
        ["history", "sponsors", "texts", "votes", "progress", "referrals"],
    ),
    "people": ("people", "person", "person", []),
    "vote": ("vote", "roll_call", "roll_call", ["votes"]),
}
LEGISCAN_KEYS = {"bill": ["bill_id"], "people": ["people_id"], "vote": ["roll_call_id"]}
LEGISCAN_FLAGS = {
    "bill": {"bill_type": None, "body": None, "history.chamber": None},
    "people": {"party": None, "role": None},
    "vote": {"chamber": None, "votes.vote_text": None},
}
LEGISCAN_DATES = {
    "bill": [
        "status_date",
        "history.date",
        "texts.date",
        "progress.date",
        "referrals.date",
        "votes.date",
    ],
    "people": [],
    "vote": ["date"],
}


def _fields(reports: list[dict]) -> dict:
    """Merge one object's field reports across sessions: required if present in every record of
    every session where the object occurs; types are the union seen."""
    out: dict[str, dict] = {}
    names = {k for r in reports for k in r["fields"]}
    for k in sorted(names):
        types = sorted({t for r in reports for t in r["fields"].get(k, {}).get("types", {})})
        required = all(r["fields"].get(k, {}).get("present_share", 0) == 1.0 for r in reports)
        out[k] = {"types": types, "required": required}
    return out


def build_legiscan(name: str) -> dict:
    import zipfile

    prof = json.loads(LEGISCAN_PROFILE.read_text())
    folder, json_key, pkey, nested = LEGISCAN_OBJECTS[name]
    reports = [p[pkey] for p in prof.values() if p[pkey]["records"]]
    fields = _fields(reports)
    nested_out = {}
    for n in nested:
        if name == "vote" and n == "votes":
            nrep = [p["roll_call_votes"] for p in prof.values() if p["roll_call_votes"]["records"]]
        else:
            nrep = [p["bill_nested"][n] for p in prof.values() if n in p["bill_nested"]]
        nested_out[n] = _fields(nrep)

    # Accepted values: read the observed distinct values from the archived datasets themselves.
    accepted: dict[str, set] = {k: set() for k in LEGISCAN_FLAGS[name]}
    for code in prof:
        zips = sorted((PHASE0_RAW / "legiscan" / code).glob("*.zip"))
        with zipfile.ZipFile(zips[-1]) as zf:
            for member in zf.namelist():
                if f"/{folder}/" not in member or not member.endswith(".json"):
                    continue
                obj = json.loads(zf.read(member))[json_key]
                for path in accepted:
                    if "." in path:
                        lst, fld = path.split(".")
                        accepted[path].update(str(i.get(fld, "")) for i in obj.get(lst) or [])
                    else:
                        accepted[path].add(str(obj.get(path, "")))

    live = live_session()
    counts = defaultdict(list)
    for code, p in prof.items():
        if code != live:
            counts[code[4]].append(p[pkey]["records"])
    return {
        "era": "legiscan",
        "object": name,
        "folder": folder,
        "json_key": json_key,
        "fields": fields,
        "nested": nested_out,
        "primary_key": LEGISCAN_KEYS[name],
        "accepted_values": {k: sorted(v) for k, v in accepted.items()},
        "date_fields": LEGISCAN_DATES[name],
        "date_format": "%Y-%m-%d",
        "row_count": {
            "min_rows": {t: math.floor(min(v) * 0.5) for t, v in counts.items()},
            "min_rows_live": 0 if name == "vote" else 1,
            "max_shrink_fraction": 0.01 if name == "bill" else None,
        },
        "notes": "Observed records per session: "
        + json.dumps({c: p[pkey]["records"] for c, p in prof.items()}),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--force", nargs="*", default=[], help="era/file contracts to regenerate")
    args = ap.parse_args()
    for era, names in ((Era.LIS_LEGACY, LEGACY_FILES), (Era.LIS_BLOB, BLOB_FILES)):
        for file in names:
            out = OUT / era.value / f"{file}.yaml"
            if out.exists() and f"{era.value}/{file}" not in args.force:
                print(f"frozen   {out.relative_to(ROOT)}")
                continue
            contract = build(era, file)
            if contract is None:
                print(f"no data  {era.value}/{file}")
                continue
            if args.check:
                print(yaml.safe_dump(contract, sort_keys=False)[:400])
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            head = (
                f"# Data contract for {era.value} {file}. Generated by "
                "scripts/gen_contracts.py from\n"
                "# the Phase 0 copies of every in-scope session, reviewed, "
                "then frozen (Phase 1, D-33).\n"
                "# Change it only on purpose, with a dated entry in docs/DECISIONS.md.\n"
            )
            out.write_text(head + yaml.safe_dump(contract, sort_keys=False, width=100))
            print(
                f"wrote    {out.relative_to(ROOT)} rows={contract['notes']} "
                f"pk={contract['primary_key']} repairs={contract['repairs']}"
            )
    for name in LEGISCAN_OBJECTS:
        out = OUT / "legiscan" / f"{name}.yaml"
        if out.exists() and f"legiscan/{name}" not in args.force:
            print(f"frozen   {out.relative_to(ROOT)}")
            continue
        contract = build_legiscan(name)
        if args.check:
            print(yaml.safe_dump(contract, sort_keys=False)[:400])
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        head = (
            f"# Data contract for LegiScan {name} objects. Generated by "
            "scripts/gen_contracts.py from\n"
            "# docs/recon/legiscan_profile.json and the archived datasets (all 12 sessions), "
            "reviewed,\n"
            "# then frozen (Phase 1, D-33). Change it only on purpose, with an entry in "
            "docs/DECISIONS.md.\n"
        )
        out.write_text(head + yaml.safe_dump(contract, sort_keys=False, width=100))
        print(f"wrote    {out.relative_to(ROOT)} accepted={contract['accepted_values']}")


if __name__ == "__main__":
    main()
