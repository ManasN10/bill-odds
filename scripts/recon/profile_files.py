"""Task 3b: profile every downloaded raw file and write schema JSON per (era, file).

For each file in each session it records:
  * encoding: try utf-8-sig, then cp1252, and say which worked (plus mojibake hints);
  * delimiter / quoting problems: rows whose field count differs from the header,
    quoted fields containing newlines, stray NUL bytes;
  * header and row count;
  * primary-key uniqueness for candidate keys, and duplicate full rows;
  * null rate per column (empty or whitespace-only counts as null);
  * date formats of every column whose name contains "date" (digits masked to 9);
  * five example rows (long values truncated).

Eras: "legacy" = legacylis.virginia.gov (1994-2024); "new" = the Azure blob (2024+).
Output: docs/recon/schemas/<era>/<file>.json, one per file name, with a header-variant list
(which sessions share which header) and a per-session block. A compact per-session table goes
to docs/recon/profile_summary.csv.

Usage:  uv run python scripts/recon/profile_files.py
"""

from __future__ import annotations

import csv
import io
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from common import RAW_DIR, RECON_DIR

ERA_OF_SOURCE = {"legacy": "legacy", "blob": "new"}
MAX_EXAMPLE_CHARS = 80

# Candidate primary keys to test, by normalized file name (lower case, no extension).
# Each entry is a list of column-name tuples; names are matched case-insensitively.
KEY_CANDIDATES: dict[str, list[tuple[str, ...]]] = {
    "bills": [("bill_id",)],
    "history": [
        ("bill_id", "history_date", "history_description"),
        ("bill_id", "history_date", "history_description", "history_refid"),
    ],
    "members": [("member_id",), ("mbr_id",), ("patron_id",)],
    "committees": [("com_code",), ("committee_id",), ("com_id",)],
    "summaries": [("summary_id",), ("bill_id", "summary_type"), ("bill_id",)],
    "sponsors": [("bill_id", "member_id"), ("bill_id", "patron_id"), ("bill_id", "mbr_id")],
    "vote": [("history_refid",), ("vote_id",)],
    "section": [("bill_id", "section_id"), ("bill_id", "section")],
    "fiscalimpactstatements": [("bill_id", "fis_id"), ("fis_id",)],
    "amendments": [("amendment_id",), ("bill_id", "amendment_id")],
    "cibillsubjects": [("bill_id", "subject_id"), ("bill_id", "subject")],
}

ACTION_DATE_RE = re.compile(r"date", re.I)


def decode(raw: bytes) -> tuple[str, str, list[str]]:
    """Return (text, encoding_used, notes)."""
    notes = []
    if raw.startswith(b"\xef\xbb\xbf"):
        notes.append("utf-8 BOM present")
    if b"\x00" in raw:
        notes.append(f"{raw.count(b'\x00')} NUL bytes")
    try:
        text = raw.decode("utf-8-sig")
        enc = "utf-8-sig"
    except UnicodeDecodeError as e:
        notes.append(f"utf-8 failed at byte {e.start}: {raw[max(0, e.start - 20) : e.start + 5]!r}")
        text = raw.decode("cp1252", errors="strict")
        enc = "cp1252"
    # Mojibake hint: UTF-8 bytes that were decoded as cp1252 somewhere upstream.
    moj = len(re.findall("â€|Ã©|Â ", text))
    if moj:
        notes.append(f"{moj} mojibake sequences (â€/Ã©/Â)")
    non_ascii = Counter(ch for ch in text if ord(ch) > 127)
    if non_ascii:
        top = " ".join(f"{c!r}x{n}" for c, n in non_ascii.most_common(8))
        notes.append("non-ascii chars: " + top)
    return text, enc, notes


def date_shape(v: str) -> str:
    return re.sub(r"\d", "9", v.strip())


def profile_file(path: Path) -> dict:
    raw = path.read_bytes()
    text, enc, notes = decode(raw)
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader)
    except StopIteration:
        return {"encoding": enc, "notes": notes + ["empty file"], "header": [], "rows": 0}
    raw_header = header
    # Some blob headers put a space before each quote (`Bill_id, "History_description"`), so
    # the csv module keeps the quotes as part of the name. Clean them, but record the raw form.
    header = [h.strip().strip('"').strip() for h in header]
    if header != [h.strip() for h in raw_header]:
        notes = notes + [f"header names contain quotes: {raw_header}"]
    n_cols = len(header)
    rows = []
    bad_width = Counter()
    bad_examples = []
    multiline = 0
    for rec in reader:
        if len(rec) != n_cols:
            bad_width[len(rec)] += 1
            if len(bad_examples) < 3:
                bad_examples.append([x[:MAX_EXAMPLE_CHARS] for x in rec])
        if any("\n" in x or "\r" in x for x in rec):
            multiline += 1
        rows.append(rec)
    good = [r for r in rows if len(r) == n_cols]

    nulls = {}
    for i, h in enumerate(header):
        empties = sum(1 for r in good if not r[i].strip())
        nulls[h] = round(empties / len(good), 4) if good else None

    lower = {h.lower(): i for i, h in enumerate(header)}
    key_results = {}
    fname = path.stem.lower()
    for cand in KEY_CANDIDATES.get(fname, []):
        if all(c in lower for c in cand):
            idx = [lower[c] for c in cand]
            keys = Counter(tuple(r[i].strip() for i in idx) for r in good)
            dups = sum(n - 1 for n in keys.values() if n > 1)
            key_results["+".join(cand)] = {"unique": dups == 0, "duplicate_rows": dups}
    # Always also test the first column alone and the whole row.
    if good:
        first = Counter(r[0].strip() for r in good)
        key_results[f"first_column({header[0]})"] = {
            "unique": all(n == 1 for n in first.values()),
            "duplicate_rows": sum(n - 1 for n in first.values() if n > 1),
        }
        full = Counter(tuple(r) for r in good)
        key_results["full_row"] = {
            "unique": all(n == 1 for n in full.values()),
            "duplicate_rows": sum(n - 1 for n in full.values() if n > 1),
        }

    dates = {}
    for i, h in enumerate(header):
        if ACTION_DATE_RE.search(h):
            vals = [r[i].strip() for r in good if r[i].strip()]
            shapes = Counter(date_shape(v) for v in vals)
            dates[h] = {
                "shapes": dict(shapes.most_common(5)),
                "min": min(vals, default=None),
                "max": max(vals, default=None),
                "example": vals[0] if vals else None,
            }

    examples = [[x[:MAX_EXAMPLE_CHARS] for x in r] for r in good[:5]]
    return {
        "bytes": len(raw),
        "encoding": enc,
        "notes": notes,
        "header": header,
        "rows": len(rows),
        "rows_wrong_width": sum(bad_width.values()),
        "wrong_width_counts": {str(k): v for k, v in bad_width.items()},
        "wrong_width_examples": bad_examples,
        "rows_with_embedded_newline": multiline,
        "null_rate": nulls,
        "keys": key_results,
        "date_columns": dates,
        "examples": examples,
    }


def canonical_file(name: str) -> str:
    """Map served names (BILLS.CSV, Fiscalimpactstatements.csv) to one display name."""
    stem = Path(name).stem.lower()
    canon = {
        "bills": "Bills", "history": "History", "members": "Members", "committees": "Committees",
        "committeemembers": "CommitteeMembers", "subcommitteemembers": "SubCommitteeMembers",
        "docket": "Docket", "subdocket": "Subdocket", "amendments": "Amendments",
        "fiscalimpactstatements": "FiscalImpactStatements", "section": "Section",
        "sponsors": "Sponsors", "summaries": "Summaries", "vote": "Vote",
        "votestatements": "VoteStatements", "cibillsubjects": "CiBillSubjects",
        "ciparentchildsubjects": "CiParentChildSubjects",
    }  # fmt: skip
    return canon.get(stem, stem)


def main() -> None:
    profiles: dict[tuple[str, str], dict[str, dict]] = defaultdict(dict)
    summary_rows = []
    for src_dir in sorted(p for p in RAW_DIR.iterdir() if p.is_dir()):
        era = ERA_OF_SOURCE.get(src_dir.name, src_dir.name)
        for sess_dir in sorted(p for p in src_dir.iterdir() if p.is_dir()):
            for f in sorted(sess_dir.iterdir()):
                if f.suffix.lower() != ".csv":
                    continue
                prof = profile_file(f)
                fname = canonical_file(f.name)
                profiles[(era, fname)][sess_dir.name] = prof
                summary_rows.append({
                    "era": era, "session_code": sess_dir.name, "file": fname,
                    "bytes": prof.get("bytes"), "encoding": prof["encoding"],
                    "rows": prof["rows"], "n_columns": len(prof["header"]),
                    "rows_wrong_width": prof.get("rows_wrong_width"),
                    "rows_with_embedded_newline": prof.get("rows_with_embedded_newline"),
                    "notes": "; ".join(prof["notes"])[:300],
                })  # fmt: skip
                print(
                    f"profiled era={era} session={sess_dir.name} file={fname} "
                    f"rows={prof['rows']} enc={prof['encoding']}",
                    file=sys.stderr,
                )

    out_root = RECON_DIR / "schemas"
    for (era, fname), by_session in sorted(profiles.items()):
        variants: dict[tuple[str, ...], list[str]] = defaultdict(list)
        for code, prof in sorted(by_session.items()):
            variants[tuple(prof["header"])].append(code)
        doc = {
            "era": era,
            "file": fname,
            "sessions": sorted(by_session),
            "header_variants": [
                {"columns": list(h), "sessions": s}
                for h, s in sorted(variants.items(), key=lambda kv: kv[1][0])
            ],
            "by_session": by_session,
        }
        out = out_root / era / f"{fname}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")

    with (RECON_DIR / "profile_summary.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(summary_rows[0]))
        w.writeheader()
        w.writerows(summary_rows)


if __name__ == "__main__":
    main()
