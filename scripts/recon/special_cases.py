"""Tasks 2, 5, 6, 8 and 9: every fact-check behind docs/RECON.md that is not in another script.

Each check is a small pure function over the raw files; main() runs them all, prints one
key=value line per headline number, and writes the full results to docs/recon/checks.json.
RECON.md quotes these outputs; rerun this script after any data refresh and compare.

Checks
  history_freshness       latest History date vs latest Bills.csv last-action date, per session
  carryovers              bills carried into each odd-year session and how they ended
  left_in_spikes          dates with many "Left in ..." actions (deadline evidence)
  governor_deadlines      the "Governor's Action Deadline" dates printed in History
  veto_rounds             "Vetoed by Governor" counts by date, split at the first deadline
  reversed_terminals      bills whose continued/failed event was later undone (they moved on)
  special_session_continuations   bills continued from a regular to a special session
  vote_join               share of tally-bearing History rows whose refid is in Vote.csv
  ordering                file-order checks (same-day order, stability across regenerations)
  history_2024_copies     legacy vs blob copies of 2024 History, bill by bill
  identity                member ids across sessions and eras; committee ids and renames
  fis_join                FiscalImpactStatements refids found in History
  docket                  which chambers and dates Docket/Subdocket cover
  examples                real bill ids for the special cases quoted in RECON.md

Usage:  uv run python scripts/recon/special_cases.py
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from datetime import date

import yaml
from action_vocab import load_patterns, match_action, normalize
from common import RAW_DIR, RECON_DIR, REPO_ROOT
from lis_io import load, parse_date

HBSB = re.compile(r"^(HB|SB)[1-9][0-9]*$")
TALLY = re.compile(r"\(\d+-Y")
LEFT_IN = re.compile(r"^[HS]?\s*Left in ")
SESSIONS = [  # (source, session) with complete History; 2024 from legacy (D-21)
    ("legacy", "20231"),
    ("legacy", "20241"),
    ("blob", "20251"),
    ("blob", "20261"),
]
ALL_FILES = SESSIONS + [
    ("legacy", "20221"),
    ("legacy", "20242"),
    ("blob", "20241"),
    ("blob", "20242"),
    ("blob", "20262"),
    ("blob", "20271"),
]


def _hist_by_bill(rows):
    out = defaultdict(list)
    for r in rows:
        out[r["Bill_id"].strip()].append(r)
    return out


def _latest_action(bill: dict) -> tuple[date | None, str]:
    acts = [
        (parse_date(bill.get(f"Last_{c}_action_date")), bill.get(f"Last_{c}_action", "").strip())
        for c in ("house", "senate", "conference", "governor")
    ]
    acts = [a for a in acts if a[0]]
    return max(acts) if acts else (None, "")


def history_freshness() -> list[dict]:
    with (RECON_DIR / "availability.csv").open() as fh:
        lm = {
            (r["source"], r["session_code"]): r["last_modified"]
            for r in csv.DictReader(fh)
            if r["file"] == "History" and r["status"] == "200" and r["variant"] == "UPPER.CSV"
        }
    out = []
    for src, code in ALL_FILES:
        hist, bills = load(src, code, "history"), load(src, code, "bills")
        if not hist or not bills:
            continue
        hmax = max(d for d in (parse_date(r["History_date"]) for r in hist) if d)
        in_hist = {r["Bill_id"].strip() for r in hist}
        later = {b["Bill_id"] for b in bills if (_latest_action(b)[0] or date.min) > hmax}
        out.append(
            {
                "source": src,
                "session_code": code,
                "history_last_modified": lm.get((src, code), ""),
                "history_rows": len(hist),
                "history_max_date": str(hmax),
                "bills": len(bills),
                "bills_without_history": sum(
                    1 for b in bills if b["Bill_id"].strip() not in in_hist
                ),
                "bills_with_last_action_after_history_max": len(later),
                "max_bills_last_action": str(max(_latest_action(b)[0] or date.min for b in bills)),
            }
        )
    return out


def carryovers() -> list[dict]:
    """Bills carried INTO an odd-year session: introduced before July 1 of the prior year."""
    out = []
    for src, code in [("legacy", "20231"), ("blob", "20251"), ("blob", "20271")]:
        year = int(code[:4])
        bills = load(src, code, "bills")
        carried = [
            b
            for b in bills
            if (parse_date(b["Introduction_date"]) or date.max) < date(year - 1, 7, 1)
        ]
        ends, ends_hbsb = Counter(), Counter()
        for b in carried:
            d, text = _latest_action(b)
            key = (str(d), "left_in" if text.startswith("Left in") else text[:40])
            ends[key] += 1
            if HBSB.match(b["Bill_id"].strip()):
                ends_hbsb[key] += 1
        out.append(
            {
                "session_code": code,
                "carried_in_all_types": len(carried),
                "carried_in_hb_sb": sum(1 for b in carried if HBSB.match(b["Bill_id"].strip())),
                "carried_over_flag_y": sum(1 for b in bills if b["Carried_over"].strip() == "Y"),
                "failed_flag_y_among_carried": sum(
                    1 for b in carried if b["Failed"].strip() == "Y"
                ),
                "failed_flag_y_among_carried_hb_sb": sum(
                    1
                    for b in carried
                    if b["Failed"].strip() == "Y" and HBSB.match(b["Bill_id"].strip())
                ),
                "latest_action_hb_sb": [
                    {"date": k[0], "action": k[1], "bills": v} for k, v in ends_hbsb.most_common()
                ],
                "latest_action": [
                    {"date": k[0], "action": k[1], "bills": v} for k, v in ends.most_common()
                ],
            }
        )
    return out


def left_in_spikes(min_count: int = 3) -> dict:
    out = {}
    for src, code in SESSIONS:
        c = Counter(
            str(parse_date(r["History_date"]))
            for r in load(src, code, "history")
            if LEFT_IN.match(r["History_description"].strip()) and HBSB.match(r["Bill_id"].strip())
        )
        out[f"{src}:{code}"] = {d: n for d, n in sorted(c.items()) if n >= min_count}
    return out


def governor_deadlines() -> dict:
    out = {}
    for src, code in SESSIONS + [("legacy", "20242"), ("blob", "20262")]:
        c = Counter(
            re.sub(r".*Deadline\s*", "", r["History_description"]).strip()
            for r in load(src, code, "history")
            if "Action Deadline" in r["History_description"]
        )
        out[f"{src}:{code}"] = dict(c.most_common(4))
    return out


def veto_rounds() -> dict:
    """Vetoes counted in two rounds, split at the reconvened session (config/session_calendar.yaml).

    Round 1: the governor acts on bills passed by the General Assembly (some vetoes are dated a
    day or two after the printed deadline, so the deadline is not a clean split).
    Round 2: bills the General Assembly sent back after acting on the governor's amendments.
    """
    cal = yaml.safe_load((REPO_ROOT / "config" / "session_calendar.yaml").read_text())["sessions"]
    out = {}
    for src, code in SESSIONS:
        split = cal[code]["dates"]["reconvened_session"]["date"]
        dates = Counter(
            parse_date(r["History_date"])
            for r in load(src, code, "history")
            if "Vetoed by Governor" in r["History_description"] and HBSB.match(r["Bill_id"].strip())
        )
        out[f"{src}:{code}"] = {
            "reconvened_session": str(split),
            "before_reconvened": sum(n for d, n in dates.items() if d < split),
            "after_reconvened": sum(n for d, n in dates.items() if d >= split),
            "total": sum(dates.values()),
            "by_date": {str(d): n for d, n in sorted(dates.items())},
        }
    return out


def reversed_terminals() -> dict:
    """Bills with a continued/failed event that later moved on (a milestone or enactment after it).

    A committee can reconsider a continuance or a kill. Labels must use the final state.
    """
    patterns = load_patterns()
    out = {}
    for src, code in SESSIONS:
        found = []
        for bill, rows in _hist_by_bill(load(src, code, "history")).items():
            if not HBSB.match(bill):
                continue
            seq = []
            for r in rows:
                marker, norm = normalize(r["History_description"])
                p = match_action(patterns, marker, norm)
                if p:
                    seq.append((r["History_date"], p))
            for i, (d, p) in enumerate(seq):
                if p["terminal_class"] in ("continued", "failed"):
                    later = [
                        q
                        for _, q in seq[i + 1 :]
                        if q["milestone"] != "none" or q["terminal_class"] == "enacted"
                    ]
                    if later:
                        found.append(
                            {
                                "bill": bill,
                                "date": d,
                                "event": p["event_type"],
                                "later": later[-1]["event_type"],
                            }
                        )
                        break
        out[f"{src}:{code}"] = {
            "bills": len(found),
            "by_event": dict(Counter(f["event"] for f in found)),
            "ended_enacted": sum(
                1
                for f in found
                if f["later"] in ("governor_approved", "enacted_reenrolled", "chapter_text")
            ),
            "examples": found[:12],
        }
    return out


def special_session_continuations() -> dict:
    out = {}
    # 2022: the legacy "221" folder is itself the 2022 Special Session I file (the regular
    # session's own files are gone), so the continued bills are looked up in that same file.
    pairs = [
        ("legacy", "20221", "legacy", "20221"),
        ("legacy", "20241", "legacy", "20242"),
        ("blob", "20261", "blob", "20262"),
    ]
    for src, code, sp_src, sp_code in pairs:
        rows = [
            r
            for r in load(src, code, "history")
            if re.search(r"Continued to \d{4} Sp\. Sess", r["History_description"])
        ]
        bills = sorted({r["Bill_id"].strip() for r in rows})
        sp_bills = {b["Bill_id"].strip(): b for b in load(sp_src, sp_code, "bills")}
        out[f"{src}:{code}"] = {
            "rows": len(rows),
            "bills": len(bills),
            "hb_sb": [b for b in bills if HBSB.match(b)],
            "wording": sorted({r["History_description"].strip()[:70] for r in rows})[:3],
            "special_file_bills": len(sp_bills),
            "special_file_hb_sb": sum(1 for b in sp_bills if HBSB.match(b)),
            "same_number_in_special_session_file": [
                {"bill": b, "chapter_id": sp_bills[b].get("Chapter_id", "").strip()}
                for b in bills
                if b in sp_bills
            ],
        }
    return out


def vote_join() -> dict:
    out = {}
    for src, code in SESSIONS + [("blob", "20241")]:
        vote_path = next(
            (p for p in (RAW_DIR / src / code).iterdir() if p.stem.lower() == "vote"), None
        )
        with vote_path.open(encoding="utf-8-sig", newline="") as fh:
            ids = {r[0].strip() for r in csv.reader(fh) if r}
        tallied = [r for r in load(src, code, "history") if TALLY.search(r["History_description"])]
        with_ref = [r for r in tallied if r["History_refid"].strip()]
        found = sum(1 for r in with_ref if r["History_refid"].strip() in ids)
        out[f"{src}:{code}"] = {
            "tally_rows": len(tallied),
            "with_refid": len(with_ref),
            "refid_in_vote_csv": found,
            "share": round(found / len(with_ref), 4) if with_ref else None,
        }
    return out


def _seqs(src, code):
    out = defaultdict(list)
    for r in load(src, code, "history"):
        out[r["Bill_id"].strip()].append(
            (parse_date(r["History_date"]), r["History_description"].strip())
        )
    return out


def ordering() -> dict:
    out = {}
    for src, code in ALL_FILES:
        s = _seqs(src, code)
        if not s:
            continue
        bad = [b for b, v in s.items() if any(v[i][0] > v[i + 1][0] for i in range(len(v) - 1))]
        out[f"date_order_violations:{src}:{code}"] = len(bad)
    a, b = _seqs("blob", "20261"), _seqs("blob", "20271")
    common = [k for k in b if k in a]
    out["carryover_bills_in_20261_and_20271"] = len(common)
    out["20271_copy_is_exact_prefix_of_20261"] = sum(1 for k in common if b[k] == a[k][: len(b[k])])
    out["20271_copy_ends_where"] = dict(Counter(b[k][-1][1][:45] for k in common).most_common(3))
    return out


def history_2024_copies() -> dict:
    la, bb = _seqs("legacy", "20241"), _seqs("blob", "20241")
    c = Counter()
    for k, seq in la.items():
        other = bb.get(k, [])
        if seq == other:
            c["identical"] += 1
        elif seq[: len(other)] == other:
            c["blob_is_truncated_prefix"] += 1
        elif sorted(seq) == sorted(other):
            c["same_rows_different_order"] += 1
        elif set(other) <= set(seq):
            c["blob_subset_reordered"] += 1
        else:
            c["different_content"] += 1
    return dict(c)


def identity() -> dict:
    out = {}
    lb = load("legacy", "20241", "bills")
    bb = {b["Bill_id"]: b["Patron_id"].strip() for b in load("blob", "20241", "bills")}
    pad = lambda p: p[0] + p[1:].zfill(4)  # noqa: E731  H173 -> H0173
    out["patron_id_zero_pad_rule_agrees_2024"] = (
        f"{sum(1 for b in lb if pad(b['Patron_id'].strip()) == bb.get(b['Bill_id']))}/{len(lb)}"
    )
    mem = {
        code: {m["MBR_MBRNO"].strip(): m["MBR_NAME"].strip() for m in load("blob", code, "members")}
        for code in ("20241", "20251", "20261", "20271")
    }
    for x, y in (("20241", "20251"), ("20251", "20261"), ("20261", "20271")):
        common = set(mem[x]) & set(mem[y])
        diff = sorted(
            (k, mem[x][k], mem[y][k])
            for k in common
            if mem[x][k].split()[-1] != mem[y][k].split()[-1]
        )
        out[f"members_{x}_{y}"] = {
            "shared_ids": len(common),
            "same_surname": len(common) - len(diff),
            "differences": diff,
        }
    com = {}
    for src, code in [
        ("legacy", "20231"),
        ("legacy", "20241"),
        ("blob", "20251"),
        ("blob", "20261"),
        ("blob", "20271"),
    ]:
        com[code] = {
            c["COM_COMNO"].strip(): c["COM_NAME"].strip() for c in load(src, code, "committees")
        }
    ids = sorted(set().union(*com.values()))
    out["committee_ids_that_change"] = {
        k: {code: com[code].get(k, "-") for code in com}
        for k in ids
        if len({com[c].get(k, "-") for c in com}) > 1
    }
    return out


def fis_join() -> dict:
    out = {}
    for code in ("20251", "20261"):
        refs = {r["History_refid"].strip() for r in load("blob", code, "history")}
        fis = load("blob", code, "fiscalimpactstatements")
        out[code] = f"{sum(1 for f in fis if f.get('HST_REFID', '').strip() in refs)}/{len(fis)}"
    return out


def docket() -> dict:
    out = {}
    for code in ("20251", "20261"):
        for kind in ("docket", "subdocket"):
            rows = load("blob", code, kind)
            ds = [parse_date(r["Doc_date"]) for r in rows]
            out[f"{kind}:{code}"] = {
                "rows": len(rows),
                "chambers": dict(Counter(r["Com_no"][0] for r in rows)),
                "dates": [str(min(ds)), str(max(ds))],
            }
    return out


def examples() -> dict:
    """Real bill ids for each RECON example, found by searching rather than hand-picked."""
    out = {}
    h26 = _hist_by_bill(load("blob", "20261", "history"))
    approved = [
        b
        for b, rows in h26.items()
        if HBSB.match(b)
        and any(r["History_description"].strip().startswith("Approved by Governor") for r in rows)
    ]
    first = sorted(approved, key=lambda b: (b[:2], int(b[2:])))[0]
    out["approval_2026"] = {
        "bill": first,
        "rows": [
            f"{r['History_date']} {r['History_description'].strip()} [{r['History_refid'].strip()}]"
            for r in h26[first]
            if "Governor" in r["History_description"] or "Chapter" in r["History_description"]
        ],
    }
    h24 = _hist_by_bill(load("legacy", "20241", "history"))
    appr24 = sorted(
        (
            b
            for b, rows in h24.items()
            if HBSB.match(b)
            and any("Approved by Governor" in r["History_description"] for r in rows)
        ),
        key=lambda b: (b[:2], int(b[2:])),
    )[0]
    out["approval_2024_legacy"] = {
        "bill": appr24,
        "rows": [
            f"{r['History_date']} {r['History_description'].strip()}"
            for r in h24[appr24]
            if "Governor" in r["History_description"] or "Chapter" in r["History_description"]
        ],
    }
    for key, src, code, bill in [
        ("continued_reversed_HB496", "blob", "20261", "HB496"),
        ("enrolled_typo_SB1453", "legacy", "20231", "SB1453"),
    ]:
        rows = _hist_by_bill(load(src, code, "history"))[bill]
        out[key] = [
            f"{r['History_date']} {r['History_description'].strip()}"
            for r in rows
            if re.search(
                r"Continu|Reconsider|Report|Enroll|Approved|Enacted", r["History_description"]
            )
        ][:8]
    b26 = {b["Bill_id"]: b for b in load("blob", "20261", "bills")}
    out["reversed_bills_bills_csv_flags"] = {
        b: {k: b26[b][k] for k in ("Carried_over", "Passed", "Approved", "Chapter_id")}
        for b in ("HB496", "HB994", "SB328", "SB729")
    }
    return out


def main() -> None:
    checks = {
        "history_freshness": history_freshness(),
        "carryovers": carryovers(),
        "left_in_spikes": left_in_spikes(),
        "governor_deadlines": governor_deadlines(),
        "veto_rounds": veto_rounds(),
        "reversed_terminals": reversed_terminals(),
        "special_session_continuations": special_session_continuations(),
        "vote_join": vote_join(),
        "ordering": ordering(),
        "history_2024_copies": history_2024_copies(),
        "identity": identity(),
        "fis_join": fis_join(),
        "docket": docket(),
        "examples": examples(),
    }
    out = RECON_DIR / "checks.json"
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(checks, indent=1, ensure_ascii=False, default=str) + "\n")
    tmp.replace(out)
    for f in checks["history_freshness"]:
        print("freshness " + " ".join(f"{k}={v}" for k, v in f.items()))
    for c in checks["carryovers"]:
        print(
            f"carryovers session={c['session_code']} all={c['carried_in_all_types']} "
            f"hb_sb={c['carried_in_hb_sb']} failed_hb_sb={c['failed_flag_y_among_carried_hb_sb']} "
            f"hb_sb_end={c['latest_action_hb_sb'][:3]} "
            f"failed={c['failed_flag_y_among_carried']} top_end={c['latest_action'][:3]}"
        )
    for k, v in checks["veto_rounds"].items():
        print(
            f"vetoes {k} reconvened={v['reconvened_session']} before={v['before_reconvened']} "
            f"after={v['after_reconvened']} total={v['total']}"
        )
    for k, v in checks["reversed_terminals"].items():
        print(
            f"reversed {k} bills={v['bills']} by_event={v['by_event']} "
            f"ended_enacted={v['ended_enacted']}"
        )
    for k, v in checks["special_session_continuations"].items():
        print(
            f"special_continuation {k} rows={v['rows']} bills={v['bills']} "
            f"hb_sb={len(v['hb_sb'])} "
            f"in_special_file={v['same_number_in_special_session_file'][:3]}"
        )
    for k, v in checks["vote_join"].items():
        print(f"vote_join {k} " + " ".join(f"{a}={b}" for a, b in v.items()))
    print("ordering " + " ".join(f"{k}={v}" for k, v in checks["ordering"].items()))
    print(
        "history_2024_copies "
        + " ".join(f"{k}={v}" for k, v in checks["history_2024_copies"].items())
    )
    print(f"fis_join {checks['fis_join']}")
    print(
        f"identity patron_pad={checks['identity']['patron_id_zero_pad_rule_agrees_2024']} "
        + " ".join(
            f"{k}={v['same_surname']}/{v['shared_ids']}"
            for k, v in checks["identity"].items()
            if k.startswith("members_")
        )
    )
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
