"""Bronze Parquet: validated raw files, typed only where the type is certain (section 1.4).

"Bronze" is the first warehouse layer: one table per source file, every original value kept,
plus provenance columns saying exactly which download each row came from. Nothing is cleaned,
filtered or joined here; Phase 2 does that in SQL, reading only bronze.

Layout: `data/warehouse/bronze/<table>/session_code=<code>/part-<stamp>__<sha12>.parquet`, one
part per validated source version, named after the archive file it came from. Closed sessions
keep one part: a new version replaces the old one. In the live session, the files listed in
`sources.LIVE_VERSIONED_FILES` keep every version (section 1.5): reading the partition gives all
of them stacked, each row tagged with the `fetched_at_utc` of the download that first saw it.
To read only the newest version, keep the rows whose `fetched_at_utc` is the partition maximum.

Typing rules:
* columns the contract types as `date` or `datetime` are parsed with that era's single format
  and stored typed; the original text is kept next to them as `<name>_raw`;
* everything else stays a string exactly as LIS wrote it, padding included (Phase 2 trims);
* `file_row_number` (1-based) keeps each row's position in its file. History has no sequence
  field, so this position is the only same-day order there is (D-22).

Determinism: rows keep file order, columns keep contract order, and the writer options are fixed,
so the same validated input always produces byte-identical Parquet.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from ingest import settings
from ingest.fetch import DATE_FORMATS, DATETIME_FORMAT_ISO, read_manifest, redact
from ingest.sources import Era, keeps_all_versions
from ingest.validate import load_contract, parse_for_contract, validated_path

log = logging.getLogger(__name__)

PROVENANCE = ["session_code", "source_era", "source_url", "fetched_at_utc", "source_sha256"]


def write_parquet(table: pa.Table, path: Path) -> None:
    """Write deterministically and atomically (temp file in the same folder, then rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".parquet")
    os.close(fd)
    try:
        pq.write_table(
            table,
            tmp,
            compression="zstd",
            compression_level=3,
            use_dictionary=True,
            write_statistics=True,
            data_page_version="2.0",
        )
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def partition_dir(table: str, session_code: str) -> Path:
    return settings.bronze_dir() / table / f"session_code={session_code}"


def part_path(table: str, session_code: str, archive_rel: str) -> Path:
    """Bronze part for one archived version: named after the archive file (`<stamp>__<sha12>`).

    Naming by stamp *and* hash, not by hash alone, matters for the live session: if a file
    changes and later changes back, the second copy of the old content is a new version with
    its own fetch time, and it must get its own part.
    """
    return partition_dir(table, session_code) / f"part-{Path(archive_rel).stem}.parquet"


def _drop_older_parts(table: str, session_code: str, keep: Path) -> None:
    """Keep one part (the version just written) in the partition."""
    for p in partition_dir(table, session_code).glob("part-*.parquet"):
        if p != keep:
            p.unlink()


def manifest_entry_for(archive_rel: str) -> dict[str, Any]:
    """The manifest line that archived this file (the one with changed=true)."""
    for e in read_manifest():
        if e.get("archive_path") == archive_rel and e.get("changed"):
            return e
    raise KeyError(f"no manifest entry archived {archive_rel}")


def _ts(iso_z: str) -> datetime:
    return datetime.fromisoformat(iso_z.replace("Z", "+00:00")).astimezone(UTC)


def _provenance(n: int, entry: dict[str, Any], era: str) -> dict[str, pa.Array]:
    return {
        "session_code": pa.array([entry["session_code"]] * n, pa.string()),
        "source_era": pa.array([era] * n, pa.string()),
        "source_url": pa.array([redact(entry["url"])] * n, pa.string()),
        "fetched_at_utc": pa.array([_ts(entry["fetched_at_utc"])] * n, pa.timestamp("s", tz="UTC")),
        "source_sha256": pa.array([entry["sha256"]] * n, pa.string()),
    }


def _parse_dates(values: list[str], fmt: str, kind: str) -> pa.Array:
    if kind == "datetime":
        parsed: list[Any] = [
            datetime.strptime(v.strip(), DATETIME_FORMAT_ISO) if v.strip() else None for v in values
        ]
        # VoteStatements times are local (Eastern) wall-clock times with no zone; stored naive.
        return pa.array(parsed, pa.timestamp("s"))
    out: list[date | None] = [
        datetime.strptime(v.strip(), fmt).date() if v.strip() else None for v in values
    ]
    return pa.array(out, pa.date32())


# --- LIS ----------------------------------------------------------------------------------------


def lis_table(era: Era, file: str, raw: bytes, entry: dict[str, Any]) -> tuple[str, pa.Table]:
    """Build the bronze table for one validated LIS file. Returns (table name, Arrow table)."""
    contract = load_contract(era, file)
    header, rows, _ = parse_for_contract(contract, raw)
    idx = {h.lower(): i for i, h in enumerate(header)}
    fmt = contract.date_format or DATE_FORMATS[era]
    n = len(rows)
    cols: dict[str, pa.Array] = {}
    for c in contract.columns:
        values = [r[idx[c.name.lower()]] for r in rows]
        if c.type in ("date", "datetime"):
            cols[c.rename] = _parse_dates(values, fmt, c.type)
            cols[f"{c.rename}_raw"] = pa.array(values, pa.string())
        else:
            cols[c.rename] = pa.array(values, pa.string())
    cols["file_row_number"] = pa.array(range(1, n + 1), pa.int64())
    cols.update(_provenance(n, entry, era.value))
    return contract.table, pa.table(cols)


def write_lis_bronze(era: Era, session_code: str, file: str, archive_rel: str) -> Path:
    """Write one validated LIS file to bronze. Reads only from data/raw/validated/ (the gate)."""
    src = validated_path(archive_rel)
    if not src.exists():
        raise FileNotFoundError(f"{archive_rel} has not passed validation; refusing to load it")
    entry = manifest_entry_for(archive_rel)
    table_name, table = lis_table(era, file, src.read_bytes(), entry)
    out = part_path(table_name, session_code, archive_rel)
    write_parquet(table, out)
    if not keeps_all_versions(session_code, file):
        _drop_older_parts(table_name, session_code, out)
    log.info(
        "bronze session_code=%s file=%s table=%s rows=%d",
        session_code,
        file,
        table_name,
        table.num_rows,
    )
    return out


# --- LegiScan -----------------------------------------------------------------------------------

LEGISCAN_TABLES = (
    "legiscan_bills",
    "legiscan_history",
    "legiscan_sponsors",
    "legiscan_texts",
    "legiscan_roll_calls",
    "legiscan_votes",
    "legiscan_people",
)
LEGISCAN_PEOPLE_ONLY = ("legiscan_people",)

# Nested bill lists that get their own table; every other nested value is kept as JSON text in
# legiscan_bills so no original value is lost. The bill's own `votes` list is one of those: it
# summarises the same roll calls as the vote/ files (every id has a file, checked for 2020 and
# 2024), but only it carries each roll call's `url` and `state_link`, so it stays as `votes_json`.
_BILL_LISTS_WITH_TABLES = {"history", "sponsors", "texts"}
_DATE_KEYS = {"date", "status_date"}


def _json_text(v: Any) -> str:
    return json.dumps(v, sort_keys=True, ensure_ascii=False)


def _records_to_table(records: list[dict[str, Any]], key_order: list[str]) -> dict[str, pa.Array]:
    """Columns from a list of flat dicts. Scalars keep their JSON type (int, str); a key whose
    values mix types, or hold lists/dicts, is stored as JSON text. `date` keys are parsed."""
    cols: dict[str, pa.Array] = {}
    for k in key_order:
        vals = [r.get(k) for r in records]
        kinds = {type(v) for v in vals if v is not None}
        if k in _DATE_KEYS:
            text = ["" if v is None else str(v) for v in vals]
            cols[k] = _parse_dates(text, DATE_FORMATS[Era.LEGISCAN], "date")
            cols[f"{k}_raw"] = pa.array(text, pa.string())
        elif kinds <= {int}:
            cols[k] = pa.array(vals, pa.int64())
        elif kinds <= {str}:
            cols[k] = pa.array(vals, pa.string())
        else:
            cols[k] = pa.array([None if v is None else _json_text(v) for v in vals], pa.string())
    return cols


def _keys(records: list[dict[str, Any]], first: list[str]) -> list[str]:
    """Column order: the given leading keys, then every other key in sorted order."""
    seen = set(first)
    rest = sorted({k for r in records for k in r} - seen)
    return first + rest


def legiscan_tables(data: dict[str, list[dict]], entry: dict[str, Any]) -> dict[str, pa.Table]:
    """Flatten one dataset into the seven bronze tables. Each child row keeps its parent id."""
    bills = sorted(data["bill"], key=lambda b: b["bill_id"])
    people = sorted(data["people"], key=lambda p: p["people_id"])
    rolls = sorted(data["vote"], key=lambda r: r["roll_call_id"])

    bill_rows = []
    hist, spons, texts = [], [], []
    for b in bills:
        row = {k: v for k, v in b.items() if k not in _BILL_LISTS_WITH_TABLES}
        # Nested objects and remaining lists become JSON text columns (suffix _json).
        for k in list(row):
            if isinstance(row[k], (list, dict)):
                row[f"{k}_json"] = _json_text(row.pop(k))
        bill_rows.append(row)
        parent = {"bill_id": b["bill_id"], "bill_number": b["bill_number"]}
        # history_position: the action's place in the bill's list. LegiScan has no sequence
        # field, and Phase 1 found the list never goes back in date, so this is event order (D-28).
        for pos, h in enumerate(b.get("history") or [], start=1):
            hist.append({**parent, "history_position": pos, **h})
        for pos, s in enumerate(b.get("sponsors") or [], start=1):
            spons.append({**parent, "list_position": pos, **s})
        for pos, t in enumerate(b.get("texts") or [], start=1):
            texts.append({**parent, "list_position": pos, **t})

    roll_rows, votes = [], []
    for r in rolls:
        roll_rows.append({k: v for k, v in r.items() if k != "votes"})
        for pos, v in enumerate(r.get("votes") or [], start=1):
            votes.append({"roll_call_id": r["roll_call_id"], "vote_position": pos, **v})

    spec = {
        "legiscan_bills": (bill_rows, ["bill_id", "bill_number", "session_id"]),
        "legiscan_history": (
            hist,
            ["bill_id", "bill_number", "history_position", "date", "action"],
        ),
        "legiscan_sponsors": (spons, ["bill_id", "bill_number", "list_position", "people_id"]),
        "legiscan_texts": (
            texts,
            ["bill_id", "bill_number", "list_position", "doc_id", "date", "type"],
        ),
        "legiscan_roll_calls": (roll_rows, ["roll_call_id", "bill_id", "date", "desc"]),
        "legiscan_votes": (
            votes,
            ["roll_call_id", "vote_position", "people_id", "vote_id", "vote_text"],
        ),
        "legiscan_people": (people, ["people_id", "name", "party", "role", "district"]),
    }
    out = {}
    for name, (records, first) in spec.items():
        cols = _records_to_table(records, _keys(records, [k for k in first if records]))
        cols.update(_provenance(len(records), entry, Era.LEGISCAN.value))
        out[name] = pa.table(cols) if records else pa.table(_provenance(0, entry, "legiscan"))
    return out


def write_legiscan_bronze(
    session_code: str, archive_rel: str, *, tables: tuple[str, ...] = LEGISCAN_TABLES
) -> dict[str, int]:
    """Write a validated LegiScan dataset to bronze; `tables` limits it (2027: people only)."""
    from ingest.legiscan import read_dataset

    src = validated_path(archive_rel)
    if not src.exists():
        raise FileNotFoundError(f"{archive_rel} has not passed validation; refusing to load it")
    entry = manifest_entry_for(archive_rel)
    built = legiscan_tables(read_dataset(src), entry)
    counts = {}
    for name in tables:
        # LegiScan keeps the newest dataset only: closed sessions do not change, and for 2027
        # only the people records are used, which change a few times a year at most.
        out = part_path(name, session_code, archive_rel)
        write_parquet(built[name], out)
        _drop_older_parts(name, session_code, out)
        counts[name] = built[name].num_rows
    log.info("bronze session_code=%s source=legiscan counts=%s", session_code, counts)
    return counts
