"""Data contracts and the validation gate (Phase 1, section 1.3).

What a data contract is
-----------------------
A contract is a written promise about a file's shape: which columns it has, which may be blank,
which values a flag may take, which columns identify a row, how many rows a session should have
and how dates are written. Each contract was generated from what Phase 0 observed in the real
files (`scripts/gen_contracts.py`), reviewed, and then frozen in `ingest/contracts/`.

Every downloaded file is checked against its contract before anything downstream may read it.
If LIS renames a column, starts writing dates differently or ships half a file, we want the
pipeline to stop with a readable diff, not to keep going and quietly publish wrong forecasts
(invariant 9, "fail loud"). The gate is physical: a file reaches `data/raw/validated/` only
through `validate_file`, and the bronze writer reads only from there.

`SchemaContractError` carries the diff and maps to exit code 2, so CI fails visibly.
"""

from __future__ import annotations

import difflib
import json
import logging
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from ingest import settings
from ingest.fetch import DATE_FORMATS, DATETIME_FORMAT_ISO, ParsedCSV, ParseError, parse_csv
from ingest.sources import Era, live_session

log = logging.getLogger(__name__)

EXIT_CONTRACT = 2


class SchemaContractError(Exception):
    """A file broke its contract. `problems` lists every violation; str() is the readable diff."""

    exit_code = EXIT_CONTRACT

    def __init__(self, where: str, problems: list[str]) -> None:
        self.where = where
        self.problems = problems
        super().__init__(f"contract violation in {where}:\n  - " + "\n  - ".join(problems))


# --- The contract model -------------------------------------------------------------------------


class Column(BaseModel):
    name: str  # the header name as LIS writes it (matched case-insensitively)
    rename: str  # snake_case name in bronze
    type: Literal["string", "date", "datetime", "flag", "int"] = "string"
    nullable: bool = True


class RowCount(BaseModel):
    """Row-count bounds.

    `min_rows` applies to closed sessions, keyed by session type ("1" regular, "2" special I).
    `min_rows_live` applies to the live session, which starts small during prefiling.
    `max_shrink_fraction` compares the live session with its last validated version: a Bills
    file that suddenly loses more than 1% of its rows is far more likely a broken export than
    a real change, because bills are never deleted from a session.
    """

    min_rows: dict[str, int] = Field(default_factory=dict)
    min_rows_live: int = 0
    max_shrink_fraction: float | None = None


class Contract(BaseModel):
    era: Era
    file: str
    table: str  # bronze table name
    layout: Literal["header", "vote_pairs"] = "header"
    repairs: list[str] = Field(default_factory=list)
    columns: list[Column]
    primary_key: list[str] = Field(default_factory=list)
    accepted_values: dict[str, list[str]] = Field(default_factory=dict)
    max_null_rate: dict[str, float] = Field(default_factory=dict)
    date_format: str | None = None
    row_count: RowCount = Field(default_factory=RowCount)
    notes: str = ""

    def column(self, name: str) -> Column:
        for c in self.columns:
            if c.name.lower() == name.lower():
                return c
        raise KeyError(name)

    @property
    def rename_map(self) -> dict[str, str]:
        return {c.name: c.rename for c in self.columns}


def contract_path(era: Era | str, file: str) -> Path:
    return settings.CONTRACTS_DIR / str(Era(era)) / f"{file}.yaml"


def load_contract(era: Era | str, file: str) -> Contract:
    path = contract_path(era, file)
    if not path.exists():
        raise SchemaContractError(f"{era}/{file}", [f"no contract at {path}"])
    with path.open(encoding="utf-8") as fh:
        return Contract.model_validate(yaml.safe_load(fh))


# --- Checks -------------------------------------------------------------------------------------


def _header_diff(expected: list[str], actual: list[str]) -> list[str]:
    """Missing, unexpected and probably-renamed columns, matched regardless of order and case."""
    exp = {e.lower(): e for e in expected}
    act = {a.lower(): a for a in actual}
    missing = [exp[k] for k in exp if k not in act]
    unexpected = [act[k] for k in act if k not in exp]
    problems: list[str] = []
    paired: set[str] = set()
    for m in missing:
        # A rename usually keeps the column's position or most of its spelling.
        pos = expected.index(m)
        same_pos = actual[pos] if pos < len(actual) and actual[pos] in unexpected else None
        close = difflib.get_close_matches(
            m, [u for u in unexpected if u not in paired], n=1, cutoff=0.6
        )
        guess = same_pos or (close[0] if close else None)
        if guess and guess not in paired:
            paired.add(guess)
            problems.append(f"renamed column? expected {m!r}, found {guess!r}")
        else:
            problems.append(f"missing column {m!r}")
    for u in unexpected:
        if u not in paired:
            problems.append(f"unexpected column {u!r}")
    dupes = [k for k, n in Counter(a.lower() for a in actual).items() if n > 1]
    for d in dupes:
        problems.append(f"duplicate header {d!r}")
    return problems


def _check_dates(value: str, col: Column, fmt: str) -> bool:
    try:
        datetime.strptime(value.strip(), DATETIME_FORMAT_ISO if col.type == "datetime" else fmt)
        return True
    except ValueError:
        return False


def check_table(
    contract: Contract,
    header: list[str],
    rows: list[list[str]],
    *,
    session_code: str,
    previous_rows: int | None = None,
) -> list[str]:
    """Return every contract violation for one parsed table (an empty list means valid)."""
    problems = _header_diff([c.name for c in contract.columns], header)
    if problems:
        return problems  # nothing else is meaningful if the columns are wrong
    idx = {h.lower(): i for i, h in enumerate(header)}
    n = len(rows)

    # Nulls: a blank (after stripping padding) counts as null, as LIS writes no other marker.
    for col in contract.columns:
        i = idx[col.name.lower()]
        nulls = sum(1 for r in rows if not r[i].strip())
        if nulls and not col.nullable:
            problems.append(f"column {col.name!r} has {nulls} null values but is not nullable")
        cap = contract.max_null_rate.get(col.name)
        if cap is not None and n and nulls / n > cap:
            problems.append(f"column {col.name!r} null rate {nulls / n:.3f} exceeds {cap:.3f}")

    # Primary key: list the first 10 duplicates.
    if contract.primary_key:
        key_idx = [idx[k.lower()] for k in contract.primary_key]
        counts = Counter(tuple(r[i].strip() for i in key_idx) for r in rows)
        dups = [k for k, c in counts.items() if c > 1]
        if dups:
            shown = ", ".join("/".join(k) for k in dups[:10])
            problems.append(
                f"primary key {contract.primary_key} has {len(dups)} duplicated values "
                f"(first 10: {shown})"
            )

    # Accepted values for flag columns.
    for name, allowed in contract.accepted_values.items():
        i = idx[name.lower()]
        bad = Counter(r[i].strip() for r in rows if r[i].strip() and r[i].strip() not in allowed)
        if bad:
            problems.append(
                f"column {name!r} has values outside {allowed}: {dict(bad.most_common(5))}"
            )

    # Dates: one explicit format per era; never guessed.
    fmt = contract.date_format or DATE_FORMATS[contract.era]
    for col in contract.columns:
        if col.type not in ("date", "datetime"):
            continue
        i = idx[col.name.lower()]
        bad_dates = [r[i] for r in rows if r[i].strip() and not _check_dates(r[i], col, fmt)]
        if bad_dates:
            problems.append(
                f"column {col.name!r}: {len(bad_dates)} values not in format "
                f"{DATETIME_FORMAT_ISO if col.type == 'datetime' else fmt!r} "
                f"(e.g. {bad_dates[:3]})"
            )

    problems += check_row_count(contract.row_count, n, session_code, previous_rows)
    return problems


def check_row_count(
    rc: RowCount, n: int, session_code: str, previous_rows: int | None
) -> list[str]:
    problems = []
    if session_code == live_session():
        if n < rc.min_rows_live:
            problems.append(f"row count {n} is below the live minimum {rc.min_rows_live}")
        if rc.max_shrink_fraction is not None and previous_rows:
            floor = previous_rows * (1 - rc.max_shrink_fraction)
            if n < floor:
                problems.append(
                    f"row count fell from {previous_rows} to {n} "
                    f"(more than {rc.max_shrink_fraction:.0%} since the last validated pull)"
                )
    else:
        session_type = session_code[4]
        floor = rc.min_rows.get(session_type)
        if floor is not None and n < floor:
            problems.append(
                f"row count {n} is below the minimum {floor} for session type {session_type}"
            )
    return problems


# --- Vote.csv: headerless "vote id, then (member, vote) pairs" -----------------------------------


def vote_pairs_to_rows(parsed: ParsedCSV) -> tuple[list[str], list[list[str]]]:
    """Reshape Vote.csv into one row per (roll call, member) with a fixed header.

    Each physical line is `vote_id, member_1, vote_1, member_2, vote_2, ...`. A line with only a
    vote id is a roll call with no member votes recorded; it becomes one row with blank member
    columns so the roll call itself is not lost. `member_position` keeps the pair's order.

    What the vote id links to: History.csv records each vote as an action with a tally, and that
    row's `History_refid` is this vote id (VoteStatements.csv uses it too, as `History_RefID`).
    So the id joins "which action" (History: bill, date, motion) to "who voted how" (this file).
    In the new era `History_refid` can also hold other references (a committee id, an agenda id,
    a surviving bill's number), so Phase 2 joins only vote-bearing actions, and allows a missing
    roll call (D-32).
    """
    header = ["Vote_id", "Line_number", "Member_position", "Member_id", "Vote"]
    rows: list[list[str]] = []
    for line_no, rec in enumerate(parsed.rows, start=1):
        vote_id, rest = rec[0], rec[1:]
        if len(rest) % 2:
            raise ParseError(
                f"Vote.csv line {line_no}: {len(rest)} fields after the vote id (expected pairs)"
            )
        if not rest:
            rows.append([vote_id, str(line_no), "", "", ""])
        for pos in range(0, len(rest), 2):
            rows.append([vote_id, str(line_no), str(pos // 2 + 1), rest[pos], rest[pos + 1]])
    return header, rows


def parse_for_contract(
    contract: Contract, raw: bytes
) -> tuple[list[str], list[list[str]], ParsedCSV]:
    """Parse raw bytes the way the contract says, returning (header, rows, parse details)."""
    if contract.layout == "vote_pairs":
        parsed = parse_csv(raw, has_header=False, repairs=contract.repairs)
        header, rows = vote_pairs_to_rows(parsed)
        return header, rows, parsed
    parsed = parse_csv(raw, has_header=True, repairs=contract.repairs)
    assert parsed.header is not None
    return parsed.header, parsed.rows, parsed


# --- The gate -----------------------------------------------------------------------------------


def validated_path(archive_rel: str) -> Path:
    """`lis/20271/Bills/<stamp>__<sha>.csv` -> `data/raw/validated/lis/20271/Bills/<same>`."""
    return settings.validated_dir() / archive_rel


def _validation_log() -> Path:
    return settings.validated_dir() / "_validation.jsonl"


def last_validated_rows(session_code: str, file: str) -> int | None:
    path = _validation_log()
    if not path.exists():
        return None
    rows = None
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            e = json.loads(line)
            if e["session_code"] == session_code and e["file"] == file and e["valid"]:
                rows = e["rows"]
    return rows


def validation_status(archive_rel: str) -> bool | None:
    """The last validation verdict recorded for an archived file: True, False, or None if never
    checked. Lets the CLI tell a version that already failed apart from one not yet checked."""
    path = _validation_log()
    if not path.exists():
        return None
    status = None
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            e = json.loads(line)
            if e["archive_path"] == archive_rel:
                status = bool(e["valid"])
    return status


def validate_file(*, era: Era, session_code: str, file: str, archive_rel: str) -> dict[str, Any]:
    """Check one archived file against its contract and, if it passes, copy it to validated/.

    Returns a summary (rows, encoding, repairs). Raises SchemaContractError on any violation,
    after logging the failure, and leaves validated/ untouched.
    """
    contract = load_contract(era, file)
    src = settings.raw_dir() / archive_rel
    raw = src.read_bytes()
    where = f"{era}/{session_code}/{file} ({archive_rel})"
    try:
        header, rows, parsed = parse_for_contract(contract, raw)
    except ParseError as exc:
        _log_validation(session_code, file, archive_rel, False, None, [str(exc)])
        raise SchemaContractError(where, [f"parse failed: {exc}"]) from None
    problems = check_table(
        contract,
        header,
        rows,
        session_code=session_code,
        previous_rows=last_validated_rows(session_code, file),
    )
    if problems:
        _log_validation(session_code, file, archive_rel, False, len(rows), problems)
        raise SchemaContractError(where, problems)

    dest = validated_path(archive_rel)
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".tmp-{dest.name}")
        shutil.copyfile(src, tmp)
        tmp.replace(dest)
    summary = {
        "rows": len(rows),
        "physical_lines": parsed.physical_lines,
        "encoding": parsed.encoding,
        "repairs": parsed.repairs,
    }
    _log_validation(session_code, file, archive_rel, True, len(rows), [], summary)
    log.info(
        "validated session_code=%s file=%s rows=%d encoding=%s repairs=%s",
        session_code,
        file,
        len(rows),
        parsed.encoding,
        parsed.repairs,
    )
    return summary


def _log_validation(
    session_code: str,
    file: str,
    archive_rel: str,
    valid: bool,
    rows: int | None,
    problems: list[str],
    extra: dict[str, Any] | None = None,
) -> None:
    path = _validation_log()
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "session_code": session_code,
        "file": file,
        "archive_path": archive_rel,
        "valid": valid,
        "rows": rows,
        "problems": problems[:20],
        **(extra or {}),
    }
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


# --- LegiScan JSON contracts --------------------------------------------------------------------

_JSON_TYPES = {
    "null": type(None),
    "bool": bool,
    "int": int,
    "float": float,
    "str": str,
    "list": list,
    "dict": dict,
}


class JsonField(BaseModel):
    types: list[str]
    required: bool = True


class LegiScanContract(BaseModel):
    """The contract for one LegiScan object type (bill, people or vote).

    Fields are checked for presence (when required) and JSON type. A field the contract does not
    know is logged as a warning, not an error: LegiScan adds optional fields over time (`alt_*`
    from 2022), and a new field cannot break anything downstream, whereas a missing one can.
    """

    era: Literal["legiscan"] = "legiscan"
    object: str
    folder: str
    json_key: str
    fields: dict[str, JsonField]
    nested: dict[str, dict[str, JsonField]] = Field(default_factory=dict)
    primary_key: list[str]
    accepted_values: dict[str, list[str]] = Field(default_factory=dict)
    date_fields: list[str] = Field(default_factory=list)
    date_format: str = "%Y-%m-%d"
    row_count: RowCount = Field(default_factory=RowCount)
    notes: str = ""


LEGISCAN_OBJECTS = ("bill", "people", "vote")


def load_legiscan_contract(name: str) -> LegiScanContract:
    path = settings.CONTRACTS_DIR / "legiscan" / f"{name}.yaml"
    with path.open(encoding="utf-8") as fh:
        return LegiScanContract.model_validate(yaml.safe_load(fh))


def _check_fields(
    obj: dict, spec: dict[str, JsonField], where: str, problems: list[str], unknown: Counter
) -> None:
    for name, f in spec.items():
        if name not in obj:
            if f.required:
                problems.append(f"{where}: missing field {name!r}")
            continue
        allowed = tuple(_JSON_TYPES[t] for t in f.types)
        v = obj[name]
        # bool is a subclass of int in Python; do not let True pass as an int or vice versa.
        if not isinstance(v, allowed) or (isinstance(v, bool) and bool not in allowed):
            problems.append(
                f"{where}: field {name!r} has type {type(v).__name__}, expected {f.types}"
            )
    for name in obj:
        if name not in spec:
            unknown[name] += 1


def check_legiscan_objects(
    contract: LegiScanContract,
    objects: list[dict],
    *,
    session_code: str,
    previous_rows: int | None = None,
) -> list[str]:
    """Every violation for one session's objects of one type (an empty list means valid)."""
    problems: list[str] = []
    unknown: Counter = Counter()
    for obj in objects:
        ident = "/".join(str(obj.get(k)) for k in contract.primary_key)
        _check_fields(obj, contract.fields, f"{contract.object} {ident}", problems, unknown)
        for lst, spec in contract.nested.items():
            for i, item in enumerate(obj.get(lst) or []):
                if isinstance(item, dict):
                    _check_fields(
                        item, spec, f"{contract.object} {ident} {lst}[{i}]", problems, unknown
                    )
        if len(problems) > 200:
            break
    if unknown:
        log.warning("legiscan_unknown_fields object=%s fields=%s", contract.object, dict(unknown))
    if len(problems) > 10:
        problems = problems[:10] + [f"... and {len(problems) - 10} more field problems"]

    keys = Counter(tuple(str(o.get(k)) for k in contract.primary_key) for o in objects)
    dups = [k for k, c in keys.items() if c > 1]
    if dups:
        shown = ", ".join("/".join(k) for k in dups[:10])
        problems.append(
            f"primary key {contract.primary_key} has {len(dups)} duplicated values "
            f"(first 10: {shown})"
        )

    def values(path: str) -> list[str]:
        if "." in path:
            lst, fld = path.split(".", 1)
            return [str(i.get(fld, "")) for o in objects for i in (o.get(lst) or [])]
        return [str(o.get(path, "")) for o in objects]

    for path, allowed in contract.accepted_values.items():
        bad = Counter(v for v in values(path) if v not in allowed)
        if bad:
            problems.append(
                f"field {path!r} has values outside {allowed}: {dict(bad.most_common(5))}"
            )
    for path in contract.date_fields:
        bad_dates = []
        for v in values(path):
            if not v:
                continue
            try:
                datetime.strptime(v, contract.date_format)
            except ValueError:
                bad_dates.append(v)
        if bad_dates:
            problems.append(
                f"field {path!r}: {len(bad_dates)} values not in format {contract.date_format!r} "
                f"(e.g. {bad_dates[:3]})"
            )
    problems += check_row_count(contract.row_count, len(objects), session_code, previous_rows)
    return problems


def validate_legiscan_dataset(*, session_code: str, archive_rel: str) -> dict[str, int]:
    """Check one archived LegiScan ZIP against the bill, people and vote contracts.

    On success the ZIP is copied to validated/ and the object counts are returned.
    """
    from ingest.legiscan import read_dataset

    src = settings.raw_dir() / archive_rel
    data = read_dataset(src)
    problems: list[str] = []
    counts: dict[str, int] = {}
    for name in LEGISCAN_OBJECTS:
        contract = load_legiscan_contract(name)
        objs = data[contract.folder]
        counts[name] = len(objs)
        prev = last_validated_rows(session_code, f"legiscan_{name}")
        problems += [
            f"{name}: {p}"
            for p in check_legiscan_objects(
                contract, objs, session_code=session_code, previous_rows=prev
            )
        ]
    where = f"legiscan/{session_code} ({archive_rel})"
    if problems:
        _log_validation(session_code, "legiscan", archive_rel, False, None, problems)
        raise SchemaContractError(where, problems)
    dest = validated_path(archive_rel)
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".tmp-{dest.name}")
        shutil.copyfile(src, tmp)
        tmp.replace(dest)
    for name, n in counts.items():
        _log_validation(session_code, f"legiscan_{name}", archive_rel, True, n, [])
    log.info("validated session_code=%s source=legiscan counts=%s", session_code, counts)
    return counts
