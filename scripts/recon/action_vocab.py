"""Task 4: build the History action vocabulary and measure pattern coverage.

Steps
  1. Read History from every downloaded session (legacy and new LIS).
  2. Normalize each History_description:
       * strip a leading chamber marker ("H ", "S ", "G ", ...) and keep it as `marker`;
       * collapse whitespace;
       * replace vote tallies "(12-Y 10-N)" -> <VOTE>, bill references -> <BILL>,
         LIS draft ids -> <DOC>, dates -> <DATE>, times -> <TIME>, any other number -> <N>.
  3. Write the frequency table docs/recon/action_strings.csv
     (normalized string, marker, row count, sessions, an example raw string).
  4. Apply sql/seeds/action_patterns.csv (first matching pattern wins, in file order) and
     report coverage by rows and by distinct strings, plus the top unmatched strings.

Usage:  uv run python scripts/recon/action_vocab.py
"""

from __future__ import annotations

import csv
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from common import RAW_DIR, RECON_DIR, REPO_ROOT
from lis_io import read_csv

PATTERNS = REPO_ROOT / "sql" / "seeds" / "action_patterns.csv"

MARKER = re.compile(r"^(?P<m>[HSGC])(?:\s+(?=\S)|\s*$)")  # "H Read first time" or a bare "H"
VOTE = re.compile(
    r"\(\s*\d+\s*-\s*Y\s+\d+\s*-\s*N(?:\s+\d+\s*-\s*A)?(?:\s+\d+\s*-\s*\w+)*\s*\)", re.I
)
DOC = re.compile(r"\b\d{8}[A-Z](?:-[A-Z]+\d*)?\b")  # LIS draft ids: 23100645D, 24107461D-H1
BILL = re.compile(r"\b(?:HB|SB|HJ|SJ|HR|SR|HJR|SJR)\s*\d+[A-Z0-9]*\b")
DATE = re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b")
TIME = re.compile(r"\b\d{1,2}:\d{2}\s*(?:[ap]\.?m\.?)?", re.I)
NUM = re.compile(r"\d+")  # also digits glued to letters, e.g. CHAP0084
WS = re.compile(r"\s+")


def normalize(desc: str) -> tuple[str, str]:
    """Return (marker, normalized string). Pure; unit-testable."""
    s = WS.sub(" ", desc).strip()
    marker = ""
    m = MARKER.match(s)
    if m:
        marker = m.group("m")
        s = s[m.end() :]
    s = VOTE.sub("<VOTE>", s)
    s = DOC.sub("<DOC>", s)
    s = BILL.sub("<BILL>", s)
    s = DATE.sub("<DATE>", s)
    s = TIME.sub("<TIME>", s)
    s = NUM.sub("<N>", s)
    return marker, WS.sub(" ", s).strip()


def read_history(path: Path) -> list[dict]:
    """Read one History file with the shared reader.

    The shared reader strips quotes and spaces from header names. Blob 20241's header is
    `Bill_id,History_date, "History_description", "History_refid"`; a plain DictReader keeps
    the quotes, the description column is never found, and every row looks blank.
    """
    return read_csv(path)


def history_files() -> list[tuple[str, str, Path]]:
    out = []
    for src in ("legacy", "blob"):
        for sess in sorted((RAW_DIR / src).glob("*")):
            for f in sess.glob("*"):
                if f.stem.lower() == "history" and f.suffix.lower() == ".csv":
                    out.append((src, sess.name, f))
    return out


def matching_patterns(patterns: list[dict], marker: str, norm: str) -> list[dict]:
    """Every pattern that matches a normalized History string, in priority order.

    `chamber_scope` semantics (the warehouse SQL must copy them exactly):
      * scope "any" or empty: the pattern applies whatever the marker;
      * otherwise the scope is a set of marker letters ("HS", "G", "HSG") and the row's
        marker must be one of them;
      * a row with NO marker (new-era governor rows such as "Approved by Governor-Chapter 5")
        matches every scope. Without this rule new-era enactments would match nothing.
    A row with a `not_pattern` matches only when that second regex does NOT match: DuckDB's
    regex engine (RE2) has no lookahead, so exclusions are written as their own column.
    """
    out = []
    for p in patterns:
        scope = p["chamber_scope"]
        if marker and scope not in ("any", "") and marker not in scope:
            continue
        if p["_re"].search(norm) and not (p["_not"] and p["_not"].search(norm)):
            out.append(p)
    return out


def match_action(patterns: list[dict], marker: str, norm: str) -> dict | None:
    """The pattern that classifies a string: the first match by `priority`, or None."""
    hits = matching_patterns(patterns, marker, norm)
    return hits[0] if hits else None


# What a pattern decides. Two patterns that match the same string but disagree on any of these
# make the priority order matter, so their overlap needs a reviewed winner (D-35, D-53).
OUTCOME_FIELDS = ("event_type", "milestone", "terminal_class")


def outcome(p: dict) -> str:
    return "/".join(p[f] for f in OUTCOME_FIELDS)


def overlap_combinations(
    patterns: list[dict], strings: list[tuple[str, str]]
) -> dict[str, dict[str, str]]:
    """The overlaps where priority order decides the classification, keyed by priorities.

    For each (marker, normalized) string, the matching patterns form a combination (their
    priorities, in order). Only combinations whose patterns disagree on event type, milestone
    or terminal class are kept. Each gets its winner, every member's outcome, which fields
    differ, and one example string (the smallest, so the choice is deterministic).
    """
    out: dict[str, dict[str, str]] = {}
    for marker, norm in sorted(set(strings)):
        hits = matching_patterns(patterns, marker, norm)
        differs = [f for f in OUTCOME_FIELDS if len({p[f] for p in hits}) > 1]
        if not differs:
            continue
        key = "|".join(p["priority"] for p in hits)
        if key in out:
            continue  # strings are sorted, so the first example kept is the smallest
        out[key] = {
            "priorities": key,
            "winner_priority": hits[0]["priority"],
            "winner_outcome": outcome(hits[0]),
            "members": "; ".join(f"{p['priority']}:{outcome(p)}" for p in hits),
            "differs_in": ",".join(differs),
            "example": f"{marker} {norm}".strip(),
        }
    return out


def committed_strings() -> list[tuple[str, str]]:
    """(marker, normalized) pairs from the committed vocabulary, docs/recon/action_strings.csv.

    It holds derived strings only, so CI can check the patterns without any raw LIS file.
    """
    with (RECON_DIR / "action_strings.csv").open(newline="") as fh:
        return [(r["marker"], r["normalized"]) for r in csv.DictReader(fh)]


def warehouse_strings(con) -> list[tuple[str, str]]:
    """(marker, normalized) pairs from the warehouse: every History string of every session.

    The SQL normalizer agrees with `normalize` on every string (tests/test_labels.py).
    """
    return con.execute("SELECT DISTINCT marker, normalized_text FROM stg_action_match").fetchall()


def load_patterns() -> list[dict]:
    if not PATTERNS.exists():
        return []
    with PATTERNS.open() as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        r["_re"] = re.compile(r["pattern"], re.I)
        r["_not"] = re.compile(r["not_pattern"], re.I) if r.get("not_pattern") else None
    return sorted(rows, key=lambda r: int(r.get("priority") or 0))


def main() -> None:
    patterns = load_patterns()
    freq: Counter = Counter()
    sessions: dict[tuple[str, str], set] = defaultdict(set)
    example: dict[tuple[str, str], str] = {}
    total = 0
    # Per (source, session) counts, so coverage can be reported by era: the same 2024 history
    # appears in both legacy and blob, and 2027 repeats the history of 2026 carryovers.
    by_file: Counter = Counter()
    file_keys: dict[tuple[str, str], Counter] = defaultdict(Counter)
    for src, code, path in history_files():
        for row in read_history(path):
            desc = row.get("History_description") or ""
            marker, norm = normalize(desc)
            key = (norm, marker)
            freq[key] += 1
            by_file[(src, code)] += 1
            file_keys[(src, code)][key] += 1
            sessions[key].add(code)
            example.setdefault(key, desc.strip())
            total += 1
    print(f"history_rows={total} distinct_normalized={len(freq)}", file=sys.stderr)

    rows = []
    matched_rows = matched_distinct = 0
    by_event: Counter = Counter()
    for (norm, marker), n in freq.most_common():
        p = match_action(patterns, marker, norm)
        if p:
            matched_rows += n
            matched_distinct += 1
            by_event[p["event_type"]] += n
        rows.append({
            "normalized": norm, "marker": marker, "rows": n,
            "n_sessions": len(sessions[(norm, marker)]),
            "first_session": min(sessions[(norm, marker)]),
            "last_session": max(sessions[(norm, marker)]),
            "event_type": p["event_type"] if p else "",
            "example": example[(norm, marker)][:200],
        })  # fmt: skip
    with (RECON_DIR / "action_strings.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    if patterns:
        print(f"coverage rows={matched_rows}/{total} = {matched_rows / total:.4%}")
        print(
            f"coverage distinct={matched_distinct}/{len(freq)} = {matched_distinct / len(freq):.4%}"
        )
        matched_keys = {(r["normalized"], r["marker"]) for r in rows if r["event_type"]}
        with (RECON_DIR / "action_coverage_by_session.csv").open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["source", "session_code", "history_rows", "matched_rows", "share"])
            for (src, code), n in sorted(by_file.items()):
                m = sum(c for k, c in file_keys[(src, code)].items() if k in matched_keys)
                w.writerow([src, code, n, m, f"{m / n:.4f}"])
                print(
                    f"coverage source={src} session={code} rows={n} matched={m} share={m / n:.4%}"
                )
        unmatched = [r for r in rows if not r["event_type"]][:50]
        with (RECON_DIR / "action_unmatched_top50.csv").open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(unmatched)
        for r in unmatched[:50]:
            print(f"unmatched rows={r['rows']} marker={r['marker']} :: {r['normalized'][:110]}")
        with (RECON_DIR / "action_event_counts.csv").open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["event_type", "rows"])
            w.writerows(by_event.most_common())


if __name__ == "__main__":
    main()
