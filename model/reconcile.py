"""Reconciliation and totals: every number on the site equals its source, exactly (Phase 4).

The site has one definition per number: rates and counts are computed once, in a mart, and the
website only formats them. These checks read the site's data tree back from disk, as it was
written, and compare it with its sources before the tree is published:

1. **Committees and legislators.** Every figure in `committees*.json` and `legislators*.json`
   equals its row in `mart_committee_bi` or `mart_legislator_bi`, exactly, before any display
   rounding (a JSON number read back is the same double the mart holds).
2. **Forecasts.** Every (bill, probability) pair anywhere in the site's JSON (the index, bill
   pages, the home lists, committee and legislator pages) and in the download CSV equals the
   run's snapshot, compared at the snapshot's precision (6 decimals). The three hold the same
   bills, none missing and none extra.
3. **Totals.** On the site: the status counts in meta.json add up to the number of bills, and
   match the index, the CSV and its recorded hash. In the warehouse, per session: enacted +
   failed + incorporated + continued + open = the in-scope bills.

4. **Scorecard.** `scorecard.json` equals the scorecard rebuilt from `reports/`.

Any difference raises ReconciliationError. `model.publish.write_tree` runs this on the staged
tree before swapping it in, so a mismatch stops the publish and the last good data stays live
(invariant 9).
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import math
from pathlib import Path

import duckdb

from model import web_contract as wc
from model.calibrate import CLIP

MAX_SHOWN = 20  # differences listed in the error; the count says how many there were


class ReconciliationError(Exception):
    """The site's data does not match its sources; nothing is published."""


def _load(tree: Path, rel: str) -> dict:
    return json.loads((tree / rel).read_text())


def _norm(v):
    """A mart value as JSON carries it: dates as ISO strings, everything else as is."""
    return v.isoformat() if isinstance(v, dt.date) else v


def _fmt(p: float | None) -> str:
    return "" if p is None else f"{p:.6f}"


# ---------------------------------------------------------------- 1. marts
def committee_differences(tree: Path, con: duckdb.DuckDBPyConnection) -> list[str]:
    fields = list(wc.CommitteeSeason.model_fields)
    now_fields = list(wc.CommitteeNow.model_fields)
    cur = con.execute(
        f"""SELECT committee_family_key, session_year, is_live_session,
                   {", ".join(fields[1:] + now_fields)} FROM mart_committee_bi"""
    )
    names = [d[0] for d in cur.description]
    mart = {}
    for row in cur.fetchall():
        r = dict(zip(names, row, strict=True))
        mart[(r["committee_family_key"], "live" if r["is_live_session"] else r["session_year"])] = r
    out = []
    for f in sorted((tree / "committees").glob("*.json")):
        c = json.loads(f.read_text())
        seasons = [(s["session_year"], s) for s in c["seasons"]]
        if c["comparison"] is not None:
            seasons.append((c["comparison"]["session_year"], c["comparison"]))
        for year, s in seasons:
            row = mart.get((c["family_key"], year))
            if row is None:
                out.append(f"committee {c['id']} {year}: no mart row")
                continue
            out += [f"committee {c['id']} {year} {k}: site {s[k]!r} != mart {_norm(row[k])!r}"
                    for k in fields[1:] if s[k] != _norm(row[k])]  # fmt: skip
        if c["now"] is not None:
            row = mart.get((c["family_key"], "live"))
            if row is None:
                out.append(f"committee {c['id']} now: no live mart row")
            else:
                for k in now_fields:
                    if c["now"][k] != _norm(row[k]):
                        out.append(f"committee {c['id']} now {k}: site {c['now'][k]!r} != mart "
                                   f"{_norm(row[k])!r}")  # fmt: skip
    listing = _load(tree, "committees.json")["committees"]
    for c in listing:  # the list page shows the same numbers as each committee's page
        detail = _load(tree, f"committees/{c['id']}.json")
        for k in ("now", "comparison"):
            if c[k] != detail[k]:
                out.append(f"committees.json {c['id']} {k} differs from its page")
    return out


def legislator_differences(tree: Path, con: duckdb.DuckDBPyConnection) -> list[str]:
    fields = [f for f in wc.MemberSeason.model_fields if f not in ("session_year", "chamber")]
    cur = con.execute(
        f"SELECT person_key, CAST(left(session_code, 4) AS INTEGER) AS session_year, "
        f"n_bills AS n_now, {', '.join(fields)} FROM mart_legislator_bi "
        f"WHERE right(session_code, 1) = '1'"
    )  # fmt: skip
    names = [d[0] for d in cur.description]
    mart = {}
    for row in cur.fetchall():
        r = dict(zip(names, row, strict=True))
        mart[(str(r["person_key"]), r["session_year"])] = r
    year = _load(tree, "legislators.json")["session_year"]
    out = []
    for f in sorted((tree / "legislators").glob("*.json")):
        m = json.loads(f.read_text())
        seasons = [*m["seasons"], *([m["comparison"]] if m["comparison"] else [])]
        for s in seasons:
            row = mart.get((m["person_key"], s["session_year"]))
            if row is None:
                out.append(f"legislator {m['id']} {s['session_year']}: no mart row")
                continue
            out += [f"legislator {m['id']} {s['session_year']} {k}: site {s[k]!r} != mart "
                    f"{_norm(row[k])!r}" for k in fields if s[k] != _norm(row[k])]  # fmt: skip
        live = mart.get((m["person_key"], year))
        if m["n_bills_now"] != (live["n_now"] if live and live["n_now"] is not None else 0):
            out.append(f"legislator {m['id']} n_bills_now: site {m['n_bills_now']} != mart")
    for m in _load(tree, "legislators.json")["members"]:
        detail = _load(tree, f"legislators/{m['id']}.json")
        if m["comparison"] != detail["comparison"] or m["n_bills_now"] != detail["n_bills_now"]:
            out.append(f"legislators.json {m['id']} differs from its page")
    return out


# ---------------------------------------------------------------- 2. forecasts
def site_probabilities(tree: Path) -> list[tuple[str, str, float | None]]:
    """(where, bill_number, p_law) for every probability the site's JSON shows."""
    pairs = [("index", r["bill_number"], r["p_law"])
             for r in _load(tree, "bills/index.json")["bills"]]  # fmt: skip
    for f in sorted((tree / "bills").glob("*.json")):
        if f.name != "index.json":
            b = json.loads(f.read_text())
            pairs.append((f"bills/{f.name}", b["bill_number"], b["p_law"]))
    home = _load(tree, "home.json")
    for part in ("movers", "on_docket", "new_bills"):
        pairs += [(f"home {part}", x["bill_number"], x["p_law"]) for x in home[part]]
    for folder in ("committees", "legislators"):
        for f in sorted((tree / folder).glob("*.json")):
            pairs += [(f"{folder}/{f.name}", x["bill_number"], x["p_law"])
                      for x in json.loads(f.read_text())["bills"]]  # fmt: skip
    return pairs


def forecast_differences(tree: Path, snapshot: dict[str, str]) -> list[str]:
    """`snapshot`: bill_number -> p_law exactly as the snapshot file stores it ('' if none)."""
    out = []
    for where, number, p in site_probabilities(tree):
        if number not in snapshot:
            out.append(f"{where} {number}: not in the snapshot")
        elif _fmt(p) != snapshot[number]:
            out.append(f"{where} {number}: site {_fmt(p)} != snapshot {snapshot[number]}")
    meta = _load(tree, "meta.json")
    rows = list(csv.DictReader(io.StringIO((tree / meta["download"]["path"]).read_text())))
    csv_p = {r["bill_number"]: r["p_law"] for r in rows}
    out += [f"download {n}: csv {csv_p.get(n)!r} != snapshot {v!r}"
            for n, v in snapshot.items() if csv_p.get(n) != v]  # fmt: skip
    out += [f"download {n}: not in the snapshot" for n in csv_p if n not in snapshot]
    index = {r["bill_number"] for r in _load(tree, "bills/index.json")["bills"]}
    out += [f"index: {n} is in the snapshot but not on the site" for n in snapshot
            if n not in index]  # fmt: skip
    return out


# ---------------------------------------------------------------- 3. totals
def totals_differences(tree: Path, con: duckdb.DuckDBPyConnection) -> list[str]:
    out = []
    meta = _load(tree, "meta.json")
    counts = meta["counts"]
    bills = _load(tree, "bills/index.json")["bills"]
    statuses = [k for k in counts if k != "bills"]
    if sum(counts[k] for k in statuses) != counts["bills"]:
        out.append(f"meta counts: {sum(counts[k] for k in statuses)} by status != "
                   f"{counts['bills']} bills")  # fmt: skip
    if counts["bills"] != len(bills):
        out.append(f"meta counts: {counts['bills']} bills != {len(bills)} in the index")
    for k in statuses:
        n = sum(b["status"] == k for b in bills)
        if counts[k] != n:
            out.append(f"meta counts {k}: {counts[k]} != {n} in the index")
    data = (tree / meta["download"]["path"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != meta["download"]["sha256"]:
        out.append("download: SHA-256 differs from meta.json")
    if len(data) != meta["download"]["bytes"] or data.count(b"\n") - 1 != meta["download"]["rows"]:
        out.append("download: size or row count differs from meta.json")
    for session, n_scope, n_sum in con.execute(
        """SELECT b.session_code, count(*),
                  count(*) FILTER (WHERE o.terminal_class IN
                                   ('enacted', 'failed', 'incorporated', 'continued', 'open'))
           FROM dim_bill AS b LEFT JOIN label_bill_outcome AS o USING (bill_key)
           WHERE b.is_in_scope GROUP BY 1 ORDER BY 1"""
    ).fetchall():
        if n_scope != n_sum:
            out.append(f"session {session}: enacted + failed + incorporated + continued + open "
                       f"= {n_sum} != {n_scope} in-scope bills")  # fmt: skip
    return out


# ---------------------------------------------------------------- 4. scorecard
def scorecard_differences(tree: Path) -> list[str]:
    """The published scorecard equals one rebuilt from the committed reports, field for field."""
    from model import scorecard  # here, not at the top: scorecard is only needed for this check

    site = wc.Scorecard.model_validate_json((tree / "scorecard.json").read_text())
    fresh = scorecard.build(site.generated_at_utc)
    if site == fresh:
        return []
    a, b = site.model_dump(mode="json"), fresh.model_dump(mode="json")
    return [f"scorecard {k}: differs from reports/" for k in ("test", "backtest") if a[k] != b[k]]


def bill_differences(tree: Path, con: duckdb.DuckDBPyConnection) -> list[str]:
    """Two promises a bill page makes. (1) The stage chances multiply to the headline chance:
    P(law) = P1 x P2 x P3 x P4, each conditional on clearing the stage before it, which the
    stage funnel tells readers. (2) The committee record beside the committee (its past rates)
    equals that committee's row in mart_committee_bi. A bill page names its committee but not
    its family key, so the name is mapped to the family through the session's own committees
    (dim_committee), then committees.json. committees.json lists a family under its family name,
    which a committee renamed since can differ from (2025-2027 House "Labor and Commerce" is
    family "Commerce and Labor"); mapping through it alone stopped every publish once such a
    committee held a bill (found by the 2025 session replay, D-67)."""
    mart = {
        (f, y): (n, k, v)
        for f, y, n, k, v in con.execute(
            """SELECT committee_family_key, session_year, n_bills_referred, kill_rate,
                      no_vote_death_rate FROM mart_committee_bi WHERE NOT is_live_session"""
        ).fetchall()
    }
    family = {(c["chamber"], c["name"]): c["family_key"]
              for c in _load(tree, "committees.json")["committees"]}  # fmt: skip
    session = _load(tree, "meta.json")["session_code"]
    chambers = {"H": "House", "S": "Senate"}  # as model/publish.py CHAMBERS
    family |= {
        (chambers[c], n): f
        for c, n, f in con.execute(
            "SELECT chamber, committee_name, committee_family_key FROM dim_committee "
            "WHERE session_code = ?",
            [session],
        ).fetchall()
    }
    out = []
    for f in sorted((tree / "bills").glob("*.json")):
        if f.name == "index.json":
            continue
        b = json.loads(f.read_text())
        stages = b.get("stage_probabilities")
        if stages is not None and b["p_law"] is not None:
            # Each stage and the product are clipped to the published range [0.005, 0.995]
            # (model/calibrate.py), so a bill with several unlikely stages has a product below
            # the floor and P(law) at it. Compared unclipped, every such bill stopped the
            # publish after crossover (2025 session replay, D-67).
            product = min(max(math.prod(v for v in stages.values() if v is not None), CLIP[0]),
                          CLIP[1])  # fmt: skip
            if abs(product - b["p_law"]) > 1e-9:
                out.append(f"bill {b['bill_number']}: stage chances multiply to {product:.6f}, "
                           f"not p_law {b['p_law']:.6f}")  # fmt: skip
        rec, com = b.get("committee_record"), b.get("committee")
        if rec is None:
            continue
        key = family.get((com["chamber"], com["name"])) if com else None
        row = mart.get((key, rec["session_year"]))
        if row is None:
            out.append(f"bill {b['bill_number']}: committee record has no mart row")
        elif (rec["n_bills_referred"], rec["kill_rate"], rec["no_vote_death_rate"]) != row:
            out.append(f"bill {b['bill_number']}: committee record {rec} != mart {row}")
    return out


def check(tree: Path, con: duckdb.DuckDBPyConnection, snapshot: dict[str, str]) -> None:
    """Every check; raises ReconciliationError listing the differences, if any."""
    found = (committee_differences(tree, con) + legislator_differences(tree, con)
             + forecast_differences(tree, snapshot) + totals_differences(tree, con)
             + scorecard_differences(tree) + bill_differences(tree, con))  # fmt: skip
    if found:
        shown = "\n  ".join(found[:MAX_SHOWN])
        more = f"\n  ... and {len(found) - MAX_SHOWN} more" if len(found) > MAX_SHOWN else ""
        raise ReconciliationError(f"{len(found)} differences; nothing published:\n  {shown}{more}")
