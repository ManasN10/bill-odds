"""Task 7: base rates per session, and a cross-check of History-derived labels against Bills.csv.

For each session it counts HB + SB bills introduced in that session, excluding budget bills
(title starts with "Budget Bill") and bills carried over from the previous session, and reports:

  * passed_both: the bill passed both chambers (Bills.csv `Passed` = Y);
  * enacted: the bill received a chapter (Bills.csv `Chapter_id` non-blank or `Approved` = Y).

The same outcomes are derived a second way, from History.csv through
sql/seeds/action_patterns.csv (enrolled -> passed both; enacted terminal class -> enacted),
and the two are compared bill by bill. Disagreements are the cases Phase 2 must handle.

Carryover rule: a bill is carried over into session year Y if its Introduction_date falls before
July 1 of year Y-1 (prefiling for session Y opens in the summer or fall of Y-1, while a carried-over
bill was introduced for session Y-1).

Usage:  uv run python scripts/recon/base_rates.py
"""

from __future__ import annotations

import csv
import re
import sys
from collections import Counter, defaultdict
from datetime import date

from action_vocab import load_patterns, match_action, normalize
from common import RECON_DIR
from lis_io import load, parse_date

# (source, session) pairs to measure. 2024 appears in both eras; legacy is the more complete copy.
SESSIONS = [
    ("legacy", "20231"),
    ("legacy", "20241"),
    ("blob", "20241"),
    ("legacy", "20242"),
    ("blob", "20251"),
    ("blob", "20261"),
    ("blob", "20262"),
    ("blob", "20271"),
]

BILL_RE = re.compile(r"^(HB|SB)[1-9][0-9]*$")


def classify(patterns, desc: str) -> dict | None:
    marker, norm = normalize(desc)
    p = match_action(patterns, marker, norm)
    return {**p, "marker": marker} if p else None


def history_outcomes(patterns, hist_rows) -> dict[str, dict]:
    """Per bill: the set of event types and terminal classes found in its History."""
    out: dict[str, dict] = defaultdict(
        lambda: {"events": set(), "terminal": [], "m2_origin": False}
    )
    for r in hist_rows:
        bill = r["Bill_id"].strip()
        p = classify(patterns, r.get("History_description", ""))
        if not p:
            continue
        o = out[bill]
        o["events"].add(p["event_type"])
        if p["terminal_class"] != "none":
            o["terminal"].append(p["terminal_class"])
        if p["milestone"] == "M2" and p["marker"] == bill[0]:
            o["m2_origin"] = True
    return out


def main() -> None:
    patterns = load_patterns()
    table, mismatches = [], []
    for src, code in SESSIONS:
        bills = load(src, code, "bills")
        hist = load(src, code, "history")
        if not bills:
            continue
        year = int(code[:4])
        cutoff = date(year - 1, 7, 1)
        hout = history_outcomes(patterns, hist)
        counts = Counter()
        for b in bills:
            bid = b["Bill_id"].strip()
            if not BILL_RE.match(bid):
                counts["excluded_not_hb_sb"] += 1
                continue
            if b["Bill_description"].strip().lower().startswith("budget bill"):
                counts["excluded_budget"] += 1
                continue
            intro = parse_date(b.get("Introduction_date"))
            if intro and intro < cutoff:
                counts["excluded_carryover_in"] += 1
                continue
            counts["introduced"] += 1
            counts[f"introduced_{bid[:2]}"] += 1
            passed = b["Passed"].strip() == "Y"
            enacted = bool(b.get("Chapter_id", "").strip()) or b["Approved"].strip() == "Y"
            counts["passed_both"] += passed
            counts["enacted"] += enacted
            counts[f"passed_both_{bid[:2]}"] += passed
            counts["vetoed_flag"] += b["Vetoed"].strip() == "Y"
            counts["carried_over_flag"] += b["Carried_over"].strip() == "Y"
            counts["approved_flag"] += b["Approved"].strip() == "Y"
            counts["chapter_id_nonblank"] += bool(b.get("Chapter_id", "").strip())

            h = hout.get(bid, {"events": set(), "terminal": [], "m2_origin": False})
            h_passed = "enrolled" in h["events"]
            h_enacted = "enacted" in h["terminal"]
            counts["h_passed_both"] += h_passed
            counts["h_enacted"] += h_enacted
            # A bill's outcome is its LAST terminal event: committees reconsider continuances
            # and kills (2026 HB496 was continued, reconsidered a week later, then enacted).
            final = h["terminal"][-1] if h["terminal"] else None
            counts["h_incorporated"] += final == "incorporated"
            counts["h_continued"] += final == "continued"
            counts["h_vetoed"] += "vetoed" in h["events"]
            if not h["events"]:
                counts["no_history"] += 1
            if h_passed != passed or h_enacted != enacted:
                mismatches.append({
                    "source": src, "session_code": code, "bill": bid,
                    "bills_passed": passed, "history_enrolled": h_passed,
                    "bills_enacted": enacted, "history_enacted": h_enacted,
                    "chapter_id": b.get("Chapter_id", "").strip(),
                    "last_governor_action": b.get("Last_governor_action", "").strip()[:80],
                    "last_house_action": b.get("Last_house_action", "").strip()[:80],
                    "last_senate_action": b.get("Last_senate_action", "").strip()[:80],
                })  # fmt: skip
        n = counts["introduced"]
        row = {
            "source": src,
            "session_code": code,
            "introduced_hb_sb": n,
            "introduced_hb": counts["introduced_HB"],
            "introduced_sb": counts["introduced_SB"],
            "excluded_budget": counts["excluded_budget"],
            "excluded_carryover_in": counts["excluded_carryover_in"],
            "passed_both": counts["passed_both"],
            "passed_both_share": round(counts["passed_both"] / n, 4) if n else None,
            "passed_both_hb_share": round(counts["passed_both_HB"] / counts["introduced_HB"], 4)
            if counts["introduced_HB"]
            else None,
            "enacted": counts["enacted"],
            "enacted_share": round(counts["enacted"] / n, 4) if n else None,
            "vetoed_flag": counts["vetoed_flag"],
            "h_passed_both": counts["h_passed_both"],
            "h_enacted": counts["h_enacted"],
            "h_incorporated": counts["h_incorporated"],
            "h_continued": counts["h_continued"],
            "h_vetoed": counts["h_vetoed"],
            "carried_over_flag": counts["carried_over_flag"],
            "no_history": counts["no_history"],
        }
        table.append(row)
        print(" ".join(f"{k}={v}" for k, v in row.items()), file=sys.stderr)

    with (RECON_DIR / "base_rates.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(table[0]))
        w.writeheader()
        w.writerows(table)
    with (RECON_DIR / "label_mismatches.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(mismatches[0]) if mismatches else ["none"])
        w.writeheader()
        w.writerows(mismatches)
    print(f"mismatches={len(mismatches)}", file=sys.stderr)


if __name__ == "__main__":
    main()
