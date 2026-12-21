"""The 2023-2024 overlap check (D-28): does LegiScan tell the same story as LIS?

    uv run python -m ingest.overlap_check             # build the overlap copy, compare, report
    uv run python -m ingest.overlap_check --no-build  # compare an existing overlap build

Why it exists. Training uses LegiScan for 2016-2022 and LIS from 2023 (D-05). If the two sources
described the same bill differently, the model would learn the difference between sources rather
than anything about bills. 2023 and 2024 are the only sessions both sources hold in full, so we
build those two sessions twice, through exactly the same SQL from the shared schema on (only the
bronze inputs differ, see `sql/macros/source_selection.sql`), and compare them bill by bill.

The training warehouse is never touched: the LegiScan copy is built into
`data/warehouse/overlap/overlap.duckdb`.

The five pass criteria were fixed in D-28 before anyone had seen the data, so they cannot have
been tuned to pass. If one fails, the fix is a mapping bug fixed in the SQL, never a threshold.
Everything else in the report is a diagnostic that does not decide the gate.

Exit codes: 0 every criterion passed; 1 a criterion failed; 2 the overlap build failed.
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import yaml

from ingest.build_warehouse import DB_PATH, REPO_ROOT, WAREHOUSE_DIR, build_variant

OVERLAP_DB = WAREHOUSE_DIR / "overlap" / "overlap.duckdb"
REPORT = REPO_ROOT / "reports" / "overlap_2023_2024.md"
SESSIONS = ("20231", "20241")
OVERLAP_VARS = {"overlap_source": "legiscan", "include_legiscan_sessions": True}

# D-28, fixed 2026-12-17 before the data was seen. Never edit these to make the check pass.
MIN_ENACTED_AGREEMENT = 0.995
MIN_TERMINAL_AGREEMENT = 0.99
MIN_MILESTONE_DATE_AGREEMENT = 0.98
MAX_BASE_RATE_GAP_POINTS = 0.5

# Reviewed causes for disagreements, found by reading both histories. Anything not listed here
# is explained automatically by the events that only one source has (see `event_difference`).
REVIEWED_CAUSES = {
    "20241:SB498": (
        'LegiScan\'s history stops at the second "Communicated to Governor" (2024-04-17) and '
        'lacks the final row "Approved by Governor-Chapter 843" (2024-05-17) that LIS has. A '
        "gap in LegiScan, not a mapping bug. It cannot affect training: no 2016-2022 bill that "
        "passed both chambers fails without a veto except 2022 SB591, a reviewed "
        "special-session case (D-27)."
    ),
}

log = logging.getLogger("overlap_check")


@dataclass
class Criterion:
    """One D-28 criterion for one session: the measured value against the fixed threshold."""

    number: int
    name: str
    session_code: str
    value: str
    threshold: str
    passed: bool
    disagreements: list[tuple] = field(default_factory=list)


def connect(main_db: Path = DB_PATH, overlap_db: Path = OVERLAP_DB) -> duckdb.DuckDBPyConnection:
    """One in-memory connection with both warehouses attached read-only: `lis` and `ls`."""
    con = duckdb.connect()
    con.execute(f"ATTACH '{main_db}' AS lis (READ_ONLY)")
    con.execute(f"ATTACH '{overlap_db}' AS ls (READ_ONLY)")
    return con


def rows(con: duckdb.DuckDBPyConnection, sql: str, params: list | None = None) -> list[tuple]:
    return con.execute(sql, params or []).fetchall()


# ---------------------------------------------------------------------------- explanations


def event_difference(con: duckdb.DuckDBPyConnection, bill_key: str) -> str:
    """Explain a disagreement by the dated events only one source has.

    Events are compared as a multiset of (date, event type), so a reordering within a day is
    not a difference; unmatched action text (event type NULL) is shown by its first words.
    """
    sql = """
        WITH a AS (
            SELECT event_date,
                   coalesce(event_type, 'unmatched: ' || left(raw_text, 40)) AS t,
                   row_number() OVER (PARTITION BY event_date, event_type, raw_text
                                      ORDER BY event_seq) AS k
            FROM {db}.fact_bill_event WHERE bill_key = ?)
        SELECT event_date, t, k FROM a"""
    lis = set(rows(con, sql.format(db="lis"), [bill_key]))
    ls = set(rows(con, sql.format(db="ls"), [bill_key]))

    def fmt(items: set) -> str:
        return "; ".join(f"{d} {t}" for d, t, _ in sorted(items)[:4]) + (
            f" (+{len(items) - 4} more)" if len(items) > 4 else ""
        )

    parts = []
    if lis - ls:
        parts.append(f"only in LIS: {fmt(lis - ls)}")
    if ls - lis:
        parts.append(f"only in LegiScan: {fmt(ls - lis)}")
    return " | ".join(parts) or "same dated events; differs in order or text within a day"


def cause(con: duckdb.DuckDBPyConnection, bill_key: str) -> str:
    return REVIEWED_CAUSES.get(bill_key) or event_difference(con, bill_key)


# ---------------------------------------------------------------------------- the five criteria


def check_scope(con, s: str) -> Criterion:
    """1. The in-scope HB/SB sets match; every difference listed."""
    only = rows(
        con,
        """SELECT coalesce(l.bill_key, g.bill_key),
                  CASE WHEN g.bill_key IS NULL THEN 'LIS only' ELSE 'LegiScan only' END
           FROM (SELECT bill_key FROM lis.dim_bill WHERE session_code = ? AND is_in_scope) l
           FULL JOIN (SELECT bill_key FROM ls.dim_bill WHERE session_code = ? AND is_in_scope) g
             USING (bill_key)
           WHERE l.bill_key IS NULL OR g.bill_key IS NULL ORDER BY 1""",
        [s, s],
    )
    n = rows(con, "SELECT count(*) FROM lis.dim_bill WHERE session_code = ? AND is_in_scope", [s])
    return Criterion(
        1,
        "In-scope HB/SB sets match",
        s,
        f"{n[0][0]:,} LIS bills; {len(only)} differ",
        "every difference explained",
        passed=all(bk in REVIEWED_CAUSES for bk, _ in only),
        disagreements=[(bk, side, cause(con, bk)) for bk, side in only],
    )


def label_pairs(con, s: str) -> list[tuple]:
    return rows(
        con,
        """SELECT l.bill_key, l.enacted, g.enacted, l.terminal_class, g.terminal_class
           FROM lis.label_bill_outcome l JOIN ls.label_bill_outcome g USING (bill_key)
           WHERE l.session_code = ? ORDER BY 1""",
        [s],
    )


def check_enacted(con, s: str) -> Criterion:
    """2. `enacted` agrees on at least 99.5% of in-scope bills."""
    pairs = label_pairs(con, s)
    diff = [p for p in pairs if p[1] != p[2]]
    rate = 1 - len(diff) / len(pairs)
    return Criterion(
        2,
        "`enacted` agrees",
        s,
        f"{rate:.2%} of {len(pairs):,} ({len(diff)} differ)",
        f">= {MIN_ENACTED_AGREEMENT:.1%}",
        rate >= MIN_ENACTED_AGREEMENT,
        [(bk, f"LIS {a} / LegiScan {b}", cause(con, bk)) for bk, a, b, _, _ in diff],
    )


def check_terminal(con, s: str) -> Criterion:
    """3. `terminal_class` agrees on at least 99%."""
    pairs = label_pairs(con, s)
    diff = [p for p in pairs if p[3] != p[4]]
    rate = 1 - len(diff) / len(pairs)
    return Criterion(
        3,
        "`terminal_class` agrees",
        s,
        f"{rate:.2%} of {len(pairs):,} ({len(diff)} differ)",
        f">= {MIN_TERMINAL_AGREEMENT:.0%}",
        rate >= MIN_TERMINAL_AGREEMENT,
        [(bk, f"LIS {a} / LegiScan {b}", cause(con, bk)) for bk, _, _, a, b in diff],
    )


def check_milestones(con, s: str) -> Criterion:
    """4. The date each milestone M1-M4 was reached agrees on at least 98% of pairs.

    The pairs are the union over both sources, so a milestone one source reached and the other
    did not counts as a disagreement.
    """
    pairs = rows(
        con,
        """SELECT bill_key, milestone, l.reached_date, g.reached_date
           FROM (SELECT * FROM lis.label_stage_timeline
                 WHERE split_part(bill_key, ':', 1) = ?) l
           FULL JOIN (SELECT * FROM ls.label_stage_timeline
                      WHERE split_part(bill_key, ':', 1) = ?) g
             USING (bill_key, milestone)
           ORDER BY 1, 2""",
        [s, s],
    )
    diff = [p for p in pairs if p[2] != p[3]]
    rate = 1 - len(diff) / len(pairs)
    return Criterion(
        4,
        "Milestone M1-M4 dates agree",
        s,
        f"{rate:.2%} of {len(pairs):,} (bill, milestone) pairs ({len(diff)} differ)",
        f">= {MIN_MILESTONE_DATE_AGREEMENT:.0%}",
        rate >= MIN_MILESTONE_DATE_AGREEMENT,
        [(f"{bk} {m}", f"LIS {a} / LegiScan {b}", cause(con, bk)) for bk, m, a, b in diff],
    )


def base_rates(con, db: str, s: str) -> tuple[float, float]:
    """(passed-both-chambers rate, enacted rate) over in-scope bills, in percent."""
    r = rows(
        con,
        f"""SELECT 100 * avg((t.bill_key IS NOT NULL)::INT), 100 * avg(o.enacted)
            FROM {db}.label_bill_outcome o
            LEFT JOIN {db}.label_stage_timeline t ON t.bill_key = o.bill_key AND t.milestone = 'M3'
            WHERE o.session_code = ?""",
        [s],
    )
    return float(r[0][0]), float(r[0][1])


def check_base_rates(con, s: str) -> Criterion:
    """5. Passed-both-chambers and enacted base rates within 0.5 points of LIS."""
    (lp, le), (gp, ge) = base_rates(con, "lis", s), base_rates(con, "ls", s)
    gap = max(abs(lp - gp), abs(le - ge))
    return Criterion(
        5,
        "Base rates within 0.5 points",
        s,
        f"passed both: LIS {lp:.2f}% / LegiScan {gp:.2f}%; enacted: LIS {le:.2f}% / "
        f"LegiScan {ge:.2f}% (largest gap {gap:.2f} pts)",
        f"<= {MAX_BASE_RATE_GAP_POINTS} pts",
        gap <= MAX_BASE_RATE_GAP_POINTS,
    )


# ---------------------------------------------------------------------------- diagnostics


def diag_event_counts(con, s: str) -> list[tuple]:
    """Per event type: total events in each source, and bills whose count differs."""
    return rows(
        con,
        """WITH l AS (SELECT bill_key, coalesce(event_type, '(unmatched)') AS t, count(*) AS n
                      FROM lis.fact_bill_event WHERE session_code = ? GROUP BY ALL),
                g AS (SELECT bill_key, coalesce(event_type, '(unmatched)') AS t, count(*) AS n
                      FROM ls.fact_bill_event WHERE session_code = ? GROUP BY ALL),
                inscope AS (SELECT bill_key FROM lis.dim_bill
                            WHERE session_code = ? AND is_in_scope)
           SELECT t, coalesce(sum(l.n), 0), coalesce(sum(g.n), 0),
                  count(*) FILTER (WHERE coalesce(l.n, 0) <> coalesce(g.n, 0))
           FROM l FULL JOIN g USING (bill_key, t)
           WHERE bill_key IN (SELECT bill_key FROM inscope)
           GROUP BY t
           HAVING count(*) FILTER (WHERE coalesce(l.n, 0) <> coalesce(g.n, 0)) > 0
           ORDER BY 4 DESC, 1""",
        [s, s, s],
    )


def diag_same_day_order(con, s: str) -> tuple[int, int]:
    """(days compared, days in the same order): (bill, date) with 2+ events and equal multisets."""
    r = rows(
        con,
        """WITH l AS (SELECT bill_key, event_date,
                             list(coalesce(event_type, '?') ORDER BY event_seq) AS seq
                      FROM lis.fact_bill_event WHERE session_code = ?
                      GROUP BY ALL HAVING count(*) > 1),
                g AS (SELECT bill_key, event_date,
                             list(coalesce(event_type, '?') ORDER BY event_seq) AS seq
                      FROM ls.fact_bill_event WHERE session_code = ?
                      GROUP BY ALL HAVING count(*) > 1)
           SELECT count(*), count(*) FILTER (WHERE l.seq = g.seq)
           FROM l JOIN g USING (bill_key, event_date)
           WHERE list_sort(l.seq) = list_sort(g.seq)""",
        [s, s],
    )
    return int(r[0][0]), int(r[0][1])


def diag_vote_tallies(con, s: str) -> tuple[int, int]:
    """(in-scope votes in LIS, matched in LegiScan with the same yeas and nays).

    Votes are paired by bill, date, event type and their order within that group. Unpaired
    "VOTE:" record lines are left out, as the features leave them out (D-46).
    """
    r = rows(
        con,
        """WITH sc AS (SELECT bill_key FROM lis.dim_bill WHERE session_code = ? AND is_in_scope),
                l AS (SELECT bill_key, event_date, event_type, yeas, nays,
                             row_number() OVER (PARTITION BY bill_key, event_date, event_type
                                                ORDER BY event_seq) AS k
                      FROM lis.fact_vote
                      WHERE event_type <> 'vote_record' AND bill_key IN (SELECT * FROM sc)),
                g AS (SELECT bill_key, event_date, event_type, yeas, nays,
                             row_number() OVER (PARTITION BY bill_key, event_date, event_type
                                                ORDER BY event_seq) AS k
                      FROM ls.fact_vote
                      WHERE event_type <> 'vote_record' AND bill_key IN (SELECT * FROM sc))
           SELECT count(*), count(*) FILTER (WHERE l.yeas IS NOT DISTINCT FROM g.yeas
                                               AND l.nays IS NOT DISTINCT FROM g.nays)
           FROM l LEFT JOIN g USING (bill_key, event_date, event_type, k)""",
        [s],
    )
    return int(r[0][0]), int(r[0][1])


def diag_sponsors(con, s: str) -> tuple[int, int, int]:
    """(bills, same chief patron, same full patron set) by person_key."""
    r = rows(
        con,
        """WITH l AS (SELECT bill_key, list(DISTINCT person_key ORDER BY person_key) AS everyone
                      FROM lis.fact_patron WHERE session_code = ? GROUP BY 1),
                g AS (SELECT bill_key, list(DISTINCT person_key ORDER BY person_key) AS everyone
                      FROM ls.fact_patron WHERE session_code = ? GROUP BY 1),
                cl AS (SELECT bill_key, chief_patron_id FROM lis.dim_bill WHERE session_code = ?),
                cg AS (SELECT bill_key, chief_patron_id FROM ls.dim_bill WHERE session_code = ?)
           SELECT count(*),
                  count(*) FILTER (WHERE cl.chief_patron_id = cg.chief_patron_id),
                  count(*) FILTER (WHERE l.everyone = g.everyone)
           FROM cl JOIN cg USING (bill_key)
           LEFT JOIN l USING (bill_key) LEFT JOIN g USING (bill_key)
           WHERE cl.bill_key IN (SELECT bill_key FROM lis.dim_bill WHERE is_in_scope)""",
        [s, s, s, s],
    )
    return int(r[0][0]), int(r[0][1]), int(r[0][2])


def diag_member_match(con, s: str) -> tuple[int, int]:
    """(LIS patron rows, rows whose member resolved to a LegiScan person) (D-25)."""
    r = rows(
        con,
        """SELECT count(*), count(*) FILTER (WHERE NOT starts_with(person_key, 'lis:'))
           FROM lis.fact_patron WHERE session_code = ?""",
        [s],
    )
    return int(r[0][0]), int(r[0][1])


# ---------------------------------------------------------------------------- feature parity

MIN_FEATURE_PARITY = 0.99  # D-29, fixed 2026-12-17


def active_features() -> list[tuple[str, str]]:
    """(name, type) of every active feature in model/feature_registry.yaml."""
    reg = yaml.safe_load((REPO_ROOT / "model" / "feature_registry.yaml").read_text())
    return [(f["name"], f["type"]) for f in reg["features"] if f["status"] == "active"]


def differs(column: str, ftype: str, a: str = "a", b: str = "b") -> str:
    """SQL that is true when two values of a feature disagree.

    Floats compare within 1e-9, so a rounding difference in the last bit is not a disagreement;
    NULL against a value is one.
    """
    if ftype == "float":
        return (
            f"(abs({a}.{column} - {b}.{column}) > 1e-9 "
            f"OR ({a}.{column} IS NULL) <> ({b}.{column} IS NULL))"
        )
    return f"({a}.{column} IS DISTINCT FROM {b}.{column})"


@dataclass
class Parity:
    """One feature in one session: rows compared and rows that differ, with examples."""

    session_code: str
    feature: str
    n_rows: int
    n_diff: int
    examples: list[tuple]

    @property
    def agreement(self) -> float:
        return 1 - self.n_diff / self.n_rows if self.n_rows else 0.0

    @property
    def passed(self) -> bool:
        return self.agreement >= MIN_FEATURE_PARITY


def feature_parity(con, features: list[tuple[str, str]] | None = None) -> list[Parity]:
    """D-29: each feature computed from LegiScan against the LIS computation, 2023-2024.

    Rows are (bill, day) pairs present in both feature tables; rows only one build has are
    reported by `spine_row_parity`. Every difference is listed (up to 5 examples per feature).
    """
    out = []
    for s in SESSIONS:
        n_rows = rows(
            con,
            """SELECT count(*) FROM lis.feat_bill_day a
               JOIN ls.feat_bill_day b USING (bill_key, snapshot_date)
               WHERE a.session_code = ?""",
            [s],
        )[0][0]
        for name, ftype in features or active_features():
            cond = differs(name, ftype)
            n_diff = rows(
                con,
                f"""SELECT count(*) FROM lis.feat_bill_day a
                    JOIN ls.feat_bill_day b USING (bill_key, snapshot_date)
                    WHERE a.session_code = ? AND {cond}""",
                [s],
            )[0][0]
            examples = rows(
                con,
                f"""SELECT bill_key, snapshot_date, a.{name}, b.{name} FROM lis.feat_bill_day a
                    JOIN ls.feat_bill_day b USING (bill_key, snapshot_date)
                    WHERE a.session_code = ? AND {cond} ORDER BY 1, 2 LIMIT 5""",
                [s],
            )
            out.append(Parity(s, name, int(n_rows), int(n_diff), examples))
    return out


def spine_row_parity(con, s: str) -> tuple[int, int, int]:
    """(rows in both, rows only in the LIS build, rows only in the LegiScan build)."""
    r = rows(
        con,
        """SELECT count(*) FILTER (WHERE a.bill_key IS NOT NULL AND b.bill_key IS NOT NULL),
                  count(*) FILTER (WHERE b.bill_key IS NULL),
                  count(*) FILTER (WHERE a.bill_key IS NULL)
           FROM (SELECT bill_key, snapshot_date FROM lis.spine_bill_day WHERE session_code = ?) a
           FULL JOIN (SELECT bill_key, snapshot_date FROM ls.spine_bill_day
                      WHERE session_code = ?) b USING (bill_key, snapshot_date)""",
        [s, s],
    )
    return int(r[0][0]), int(r[0][1]), int(r[0][2])


# ---------------------------------------------------------------------------- report


def run_checks(con) -> list[Criterion]:
    checks = (check_scope, check_enacted, check_terminal, check_milestones, check_base_rates)
    return [check(con, s) for s in SESSIONS for check in checks]


def render(con, criteria: list[Criterion]) -> str:
    passed = all(c.passed for c in criteria)
    out = [
        "# Overlap check, 2023-2024: LegiScan against LIS (D-28)",
        "",
        "Generated by `uv run python -m ingest.overlap_check`; do not edit by hand. Derived data "
        "only. Sources: LIS data files (https://lis.virginia.gov/data-files) and LegiScan "
        "(CC BY 4.0, https://legiscan.com).",
        "",
        "Both sessions are built twice through the same SQL from the shared schema on: once from "
        "LIS (the training warehouse) and once from LegiScan (a separate overlap build). The five "
        "criteria were fixed in D-28 before the data was seen.",
        "",
        f"**Result: {'PASS' if passed else 'FAIL'}.**",
        "",
    ]
    names = {c.number: c.name for c in criteria}
    for n in sorted(names):
        out += [
            f"## {n}. {names[n]}",
            "",
            "| Session | Value | Threshold | Result |",
            "|---|---|---|---|",
        ]
        these = [c for c in criteria if c.number == n]
        for c in these:
            result = "pass" if c.passed else "FAIL"
            out.append(f"| {c.session_code} | {c.value} | {c.threshold} | {result} |")
        dis = [(c.session_code, *d) for c in these for d in c.disagreements]
        out.append("")
        if dis:
            out += [
                "Every disagreement:",
                "",
                "| Session | Bill | Values | Cause |",
                "|---|---|---|---|",
            ]
            out += [f"| {s} | {b} | {v} | {why} |" for s, b, v, why in dis]
        else:
            out.append("No disagreements.")
        out.append("")

    parity = feature_parity(con)
    out += [
        "## Feature parity (D-29)",
        "",
        "Every active feature of `feat_bill_day`, computed from LegiScan, against the LIS "
        f"computation, on the (bill, day) rows both builds have. Threshold: at least "
        f"{MIN_FEATURE_PARITY:.0%} of rows agree (floats within 1e-9).",
        "",
        "| Session | Rows in both | Rows only LIS | Rows only LegiScan |",
        "|---|---|---|---|",
    ]
    for s in SESSIONS:
        both, only_l, only_g = spine_row_parity(con, s)
        out.append(f"| {s} | {both:,} | {only_l:,} | {only_g:,} |")
    worst = sorted(parity, key=lambda p: p.agreement)
    n_feat = len({p.feature for p in parity})
    n_all_equal = sum(1 for p in parity if p.n_diff == 0)
    out += [
        "",
        f"{n_all_equal} of {len(parity)} (feature, session) pairs agree on every row "
        f"({n_feat} features x {len(SESSIONS)} sessions). "
        f"**{'PASS' if all(p.passed for p in parity) else 'FAIL'}.**",
        "",
    ]
    diffs = [p for p in worst if p.n_diff]
    if diffs:
        out += [
            "| Session | Feature | Agreement | Differing | Examples (bill, day, LIS / LegiScan) |",
            "|---|---|---|---|---|",
        ]
        out += [
            f"| {p.session_code} | {p.feature} | {p.agreement:.4%} | {p.n_diff:,} | "
            + "; ".join(f"{b} {d} {x} / {y}" for b, d, x, y in p.examples)
            + " |"
            for p in diffs
        ]
    else:
        out.append("No feature differs on any row.")
    out.append("")

    out += ["## Diagnostics (do not decide the gate)", ""]
    for s in SESSIONS:
        days, same = diag_same_day_order(con, s)
        votes, votes_same = diag_vote_tallies(con, s)
        bills, chief_same, set_same = diag_sponsors(con, s)
        prow, presolved = diag_member_match(con, s)
        out += [
            f"### {s}",
            "",
            "| Diagnostic | Value |",
            "|---|---|",
            f"| Same-day order (days with 2+ events and the same events in both) | "
            f"{same:,} of {days:,} in the same order ({same / max(days, 1):.2%}) |",
            f"| Vote tallies (in-scope LIS votes matched in LegiScan with equal yeas and nays) | "
            f"{votes_same:,} of {votes:,} ({votes_same / max(votes, 1):.2%}) |",
            f"| Filing chief patron | {chief_same:,} of {bills:,} bills equal "
            f"({chief_same / max(bills, 1):.2%}) |",
            f"| Full patron list (final lists, by person) | {set_same:,} of {bills:,} bills equal "
            f"({set_same / max(bills, 1):.2%}) |",
            f"| Member crosswalk (LIS patron rows resolved to a LegiScan person, D-25) | "
            f"{presolved:,} of {prow:,} ({presolved / max(prow, 1):.2%}) |",
            "",
            "Event types whose per-bill count differs on at least one in-scope bill "
            "(totals over in-scope bills):",
            "",
            "| Event type | LIS events | LegiScan events | Bills differing |",
            "|---|---|---|---|",
        ]
        counts = diag_event_counts(con, s)
        out += [f"| {t} | {a:,} | {b:,} | {n:,} |" for t, a, b, n in counts] or ["| (none) | | | |"]
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--no-build", action="store_true", help="reuse the existing overlap build")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if not args.no_build:
        log.info("event=overlap_build_start db=%s", OVERLAP_DB)
        if not build_variant(OVERLAP_DB, OVERLAP_VARS):
            log.error("event=overlap_build_failed log=%s", OVERLAP_DB.parent / "overlap_dbt")
            return 2
    con = connect()
    try:
        criteria = run_checks(con)
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        tmp = REPORT.with_suffix(".md.tmp")
        tmp.write_text(render(con, criteria))
        tmp.replace(REPORT)
    finally:
        con.close()
    for c in criteria:
        log.info(
            "event=criterion n=%d session_code=%s passed=%s value=%r",
            c.number,
            c.session_code,
            c.passed,
            c.value,
        )
    ok = all(c.passed for c in criteria)
    log.info("event=%s report=%s", "overlap_pass" if ok else "overlap_fail", REPORT)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
