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
import html
import io
import json
import logging
import re
import shutil
from collections.abc import Callable
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import jsonschema
import yaml

from ingest.build_warehouse import DB_PATH
from model import reconcile, scorecard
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
    "reconvened_return_deadline": "Governor's deadline after the reconvened session",
    "revised_adjournment": "Revised adjournment",
    "scheduled_adjournment": "Scheduled adjournment",
    "schedule_revised_on": "Session schedule revised",
    "special_session_adjournment": "Special session adjournment",
    "final_outcomes_settled": "Final outcomes settled",
    "laws_effective": "New laws take effect",
}
# Summary stages in legislative order; the "latest" summary is the furthest along.
SUMMARY_ORDER = {"introduced": 0, "passed_house": 1, "passed_senate": 1, "passed": 2}
PATRON_ROLES = ("chief_patron", "chief_co_patron", "co_patron")
# The label's death stage of a deadline death -> the deadline that ended it (label [7]: a bill
# its own chamber has not passed dies at crossover, one only its own chamber passed at
# adjournment, one both passed but never enrolled at the governor's deadline, D-57).
DEATH_STAGE_DEADLINE = {"origin_chamber": "crossover", "second_chamber": "adjournment",
                        "conference": "enrollment", "governor": "governor"}  # fmt: skip
DRIVERS_NOTE = (
    "Each effect is roughly how much this factor moves the chance on its own. The effects "
    "overlap, so they do not add up to the forecast. These are patterns the model learned from "
    "past sessions, not causes."
)
OVERDUE_DAYS = 7  # a governor-stage bill still awaiting its record this long after the deadline
MOVER_MIN_CHANGE = 0.01  # a move under 1 point is noise on a page that shows whole percentages
MOVERS_MAX = 10
ONE_DAY = dt.timedelta(days=1)
DIGEST_MIN_MOVE = 0.15  # D-15: an email for a move of 15 points or more
# Event kinds that change a bill's stage or settle it; referrals and filings do not.
DIGEST_STAGE_KINDS = ("committee", "floor", "enrolled", "governor", "law", "ended")
NEW_BILL_DAYS = 7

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
               o.resolution_date, o.resolution_reason, o.chapter_number, o.incorporated_into,
               o.death_stage, ev.last_text, coalesce(b.first_event_date, b.introduction_date)
        FROM dim_bill AS b
        JOIN label_bill_outcome AS o USING (bill_key)
        LEFT JOIN dim_member AS m
          ON m.session_code = b.session_code AND m.person_key = b.chief_patron_id
        LEFT JOIN (SELECT bill_key, max(event_date) AS last_date,
                          arg_max(raw_text, (event_date, event_seq)) AS last_text
                   FROM fact_bill_event
                   WHERE session_code = ? AND event_date <= ? GROUP BY bill_key) AS ev
          USING (bill_key)
        WHERE b.session_code = ? AND b.is_in_scope
        """,
        [session_code, as_of, session_code],
    ).fetchall()
    keys = ("bill_number", "chamber", "title_short", "title_full", "patron_name", "patron_party",
            "is_carryover", "updated_at", "resolution_date", "resolution_reason",
            "chapter_number", "incorporated_into", "death_stage", "last_action_text",
            "first_seen")  # fmt: skip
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


def display_text(text: str) -> str:
    """A summary as a reader should see it. LIS writes HTML entities into its summaries and the
    warehouse keeps them as written (`&nbsp;` in 413 of 2026's 4,499 summaries), so the page
    would show "&nbsp;" literally: decode them, turn no-break spaces into spaces, and collapse
    runs of spaces. Display only; the warehouse value is unchanged."""
    text = html.unescape(text).replace("\xa0", " ")
    return re.sub(r"[ \t]+", " ", text).strip()


def summaries(con: duckdb.DuckDBPyConnection, session_code: str) -> dict[str, wc.Summaries]:
    found: dict[str, dict[str, tuple[int, str]]] = {}
    for key, stage, raw in con.execute(
        """SELECT bill_key, version_stage, summary_plain FROM fact_bill_version
           WHERE session_code = ? AND version_kind = 'summary' AND summary_plain IS NOT NULL
           ORDER BY bill_key, version_stage""",
        [session_code],
    ).fetchall():
        text = display_text(raw)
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
    return {k: c for k, (c, _) in current_committee_keys(con, session_code, as_of).items()}


def current_committee_keys(
    con: duckdb.DuckDBPyConnection, session_code: str, as_of: dt.date
) -> dict[str, tuple[wc.Committee, str]]:
    """As current_committees, with each committee's family key (stable across sessions)."""
    rows = con.execute(
        """
        SELECT s.bill_key, arg_max(c.committee_name, s.entry_seq), arg_max(c.chamber, s.entry_seq),
               arg_max(s.committee_family_key, s.entry_seq)
        FROM fact_committee_stay AS s
        JOIN dim_committee AS c USING (session_code, committee_family_key)
        WHERE s.session_code = ? AND s.entry_date <= ?
          AND (s.exit_date IS NULL OR s.exit_date > ?) AND s.stage_deadline >= ?
        GROUP BY s.bill_key
        """,
        [session_code, as_of, as_of, as_of],
    ).fetchall()
    return {k: (wc.Committee(name=n, chamber=CHAMBERS[c]), f) for k, n, c, f in rows}


def committee_records(
    con: duckdb.DuckDBPyConnection, session_code: str
) -> dict[str, wc.CommitteeRecord]:
    """Each committee family's record in the latest earlier session of the same length (odd
    years are short sessions, even years long ones), keyed by family. Read from the mart, never
    recomputed: the site has one definition per number."""
    rows = con.execute(
        """
        WITH cur AS (SELECT session_year FROM dim_session WHERE session_code = ?),
        prior AS (
            SELECT max(m.session_year) AS y FROM mart_committee_bi AS m, cur
            WHERE m.session_year < cur.session_year AND m.session_year % 2 = cur.session_year % 2
              AND NOT m.is_live_session
        )
        SELECT m.committee_family_key, m.session_year, m.n_bills_referred, m.kill_rate,
               m.no_vote_death_rate
        FROM mart_committee_bi AS m JOIN prior ON m.session_year = prior.y
        WHERE m.n_bills_referred > 0
        """,
        [session_code],
    ).fetchall()
    return {
        f: wc.CommitteeRecord(session_year=y, n_bills_referred=n, kill_rate=k,
                              no_vote_death_rate=v)
        for f, y, n, k, v in rows
    }  # fmt: skip


def companions(con: duckdb.DuckDBPyConnection, session_code: str) -> dict[str, list[str]]:
    """The other in-scope bills of this session in the same companion group."""
    out: dict[str, list[str]] = {}
    for key, other in con.execute(
        """
        SELECT a.bill_key, b.bill_number
        FROM dim_bill AS a JOIN dim_bill AS b
          ON b.session_code = a.session_code AND b.companion_group_id = a.companion_group_id
         AND b.bill_key <> a.bill_key
        WHERE a.session_code = ? AND a.is_in_scope AND b.is_in_scope
        ORDER BY a.bill_key, left(b.bill_number, 2), CAST(substr(b.bill_number, 3) AS INTEGER)
        """,
        [session_code],
    ).fetchall():
        out.setdefault(key, []).append(other)
    return out


# LIS event types -> chart marker kinds. Milestones and terminal events are mapped by their
# own columns in bill_events; these are the other actions worth a marker.
EVENT_MARKERS = {
    "prefiled": "filed", "introduced": "filed", "referred": "referred", "rereferred": "referred",
    "vetoed": "governor", "veto_received": "governor", "governor_amendments_received": "governor",
    "governor_amendments_returned": "governor", "governor_amendments_adopted": "governor",
    "veto_overridden": "governor",
}  # fmt: skip
MAX_EVENTS = 60


def bill_events(
    con: duckdb.DuckDBPyConnection, session_code: str, as_of: dt.date
) -> dict[str, list[wc.BillEvent]]:
    """Chart markers per bill: one per kind and day (the first that day), dated on or before
    `as_of`, at most MAX_EVENTS (the latest kept)."""
    rows = con.execute(
        """
        SELECT bill_key, event_date, event_type, milestone, terminal_class, raw_text
        FROM fact_bill_event
        WHERE session_code = ? AND event_date <= ?
          AND (milestone IS NOT NULL OR terminal_class IS NOT NULL
               OR event_type LIKE 'subcommittee%' OR list_contains(?, event_type))
        ORDER BY bill_key, event_date, event_seq
        """,
        [session_code, as_of, list(EVENT_MARKERS)],
    ).fetchall()
    milestone_kind = {"M1": "committee", "M2": "floor", "M3": "enrolled", "M4": "law"}
    out: dict[str, list[wc.BillEvent]] = {}
    seen: set[tuple] = set()
    for key, day, etype, milestone, terminal, text in rows:
        if milestone:
            kind = milestone_kind[milestone]
        elif terminal:
            kind = "ended"
        elif etype.startswith("subcommittee"):
            kind = "subcommittee"
        else:
            kind = EVENT_MARKERS[etype]
        if (key, day, kind) in seen:
            continue
        seen.add((key, day, kind))
        out.setdefault(key, []).append(wc.BillEvent(date=day, kind=kind, text=text))
    return {k: v[-MAX_EVENTS:] for k, v in out.items()}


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


def session_dates(con: duckdb.DuckDBPyConnection, session_code: str) -> dict:
    """The session's calendar from dim_session (the warehouse's copy of the session calendar)."""
    cols = ("day_1", "crossover_date", "adjournment_date", "governor_action_deadline",
            "final_outcomes_settled", "scheduled_length_days")  # fmt: skip
    row = con.execute(f"SELECT {', '.join(cols)} FROM dim_session WHERE session_code = ?",
                      [session_code]).fetchone()  # fmt: skip
    return dict(zip(cols, row, strict=True))


def deadline_passed(
    con: duckdb.DuckDBPyConnection, session_code: str, as_of: dt.date, keys: list[str]
) -> dict[str, wc.AwaitingRecord]:
    """For bills the record still shows open but whose deadline has already passed as of
    `as_of` (the scorer's "past_deadline", D-56): which deadline, by the spine's own rules
    (spine_bill_day [5]), read from events dated on or before `as_of`. The first rule that
    applies wins, in the spine's order: crossover, a committee deadline, the enrollment cut-off.
    """
    if not keys:
        return {}
    rows = con.execute(
        """
        WITH ev AS (
            SELECT e.bill_key,
                   min(e.event_date) FILTER (WHERE e.milestone IN ('M2', 'M3', 'M4')) AS origin,
                   min(e.event_date) FILTER (WHERE e.event_type = 'passed_chamber'
                                               AND e.chamber <> b.chamber_of_origin) AS second,
                   min(e.event_date) FILTER (WHERE e.milestone IN ('M3', 'M4')) AS enrolled
            FROM fact_bill_event AS e JOIN dim_bill AS b USING (bill_key)
            WHERE e.session_code = ? AND e.event_date <= ? GROUP BY e.bill_key
        ),
        stay AS (
            SELECT bill_key, arg_max_null(stage_deadline, (entry_date, entry_seq)) AS deadline,
                   arg_max_null(exit_date, (entry_date, entry_seq)) AS exit_date,
                   max(entry_date) AS entry_date
            FROM fact_committee_stay WHERE session_code = ? AND entry_date <= ? GROUP BY bill_key
        )
        SELECT b.bill_key,
               CASE
                   WHEN ? >= s.crossover_date AND (ev.origin IS NULL) THEN 'crossover'
                   WHEN st.deadline <= ? AND st.entry_date <= st.deadline
                        AND (st.exit_date IS NULL OR st.exit_date > ?) THEN 'committee'
                   WHEN ? >= s.governor_action_deadline AND ev.second IS NOT NULL
                        AND ev.enrolled IS NULL THEN 'enrollment'
               END AS kind,
               s.crossover_date, st.deadline, s.governor_action_deadline
        FROM dim_bill AS b JOIN dim_session AS s USING (session_code)
        LEFT JOIN ev USING (bill_key) LEFT JOIN stay AS st USING (bill_key)
        WHERE b.session_code = ? AND list_contains(?, b.bill_key)
        """,
        [session_code, as_of, session_code, as_of, as_of, as_of, as_of, as_of, session_code,
         keys],
    ).fetchall()  # fmt: skip
    out = {}
    for key, kind, crossover, stay_deadline, governor in rows:
        if kind is None:  # the scorer and this rule disagree: stop rather than guess
            raise ValueError(f"{key}: past its deadline for the scorer, but no rule applies")
        day = {"crossover": crossover, "committee": stay_deadline, "enrollment": governor}[kind]
        out[key] = wc.AwaitingRecord(deadline=kind, deadline_date=day)
    return out


def awaiting_record(b: dict, today: dt.date, settled: dt.date | None) -> wc.AwaitingRecord | None:
    """A bill the label calls failed only because a deadline passed with no recorded action.

    Shown as "awaiting official record" (owner, 2026-12-23), never as failed, until LIS records
    what happened. History never records about 1-2% of these deaths (15-80 bills a session,
    2016-2026), so outside the governor stage the status ends when outcomes settle, and the bill
    then shows as not passed. At the governor stage it never ends here: an enrolled bill the
    governor does not act on becomes law without a signature.
    """
    if b["resolution_reason"] != "deadline_passed":
        return None
    kind = DEATH_STAGE_DEADLINE[b["death_stage"]]
    if kind != "governor" and settled is not None and today > settled:
        return None
    return wc.AwaitingRecord(deadline=kind, deadline_date=b["resolution_date"])


def docket_on(
    con: duckdb.DuckDBPyConnection, session_code: str, day: dt.date
) -> list[tuple[str, wc.Committee]]:
    """(bill_key, committee) for every bill on a committee or subcommittee docket on `day`.

    One row per bill: the lowest docket number, rows with no number last, then the name. Not
    `arg_min(name, docket_no)`: it skips rows whose docket_no is NULL (322 of 2025's 2,299, all
    Senate), so a bill whose only row had none got no committee and the publish stopped on
    it (the 2025 replay, D-67)."""
    rows = con.execute(
        """
        SELECT d.bill_key, c.committee_name, c.chamber
        FROM fact_docket AS d
        JOIN dim_committee AS c USING (session_code, committee_family_key)
        WHERE d.session_code = ? AND d.meeting_date = ?
        QUALIFY row_number() OVER (
            PARTITION BY d.bill_key
            ORDER BY d.docket_no NULLS LAST, c.committee_name, c.chamber
        ) = 1
        ORDER BY d.bill_key
        """,
        [session_code, day],
    ).fetchall()
    return [(k, wc.Committee(name=n, chamber=CHAMBERS[c])) for k, n, c in rows]


def digest_payload(
    payloads: dict[str, wc.Contract], as_of: dt.date, tomorrow: dt.date, now: dt.datetime
) -> wc.Digest:
    """The day's digest (D-15), from the bill pages just built, so an email can never say
    something the site does not. Stage change: a committee, floor, enrolment, governor or
    final action recorded after the bill's previous forecast day, up to the forecast day (so a
    day the forecasts were held is not lost). Move: |24-hour change| of 15 points or more.
    Hearing: on a committee docket the next day."""
    items = []
    for rel, b in sorted(payloads.items()):
        if not (rel.startswith("bills/") and isinstance(b, wc.BillDetail)):
            continue
        since = max((t.date for t in b.trajectory if t.date < as_of), default=as_of - ONE_DAY)
        acted = [e for e in b.events if since < e.date <= as_of and e.kind in DIGEST_STAGE_KINDS]
        moved = b.p_law_change_24h is not None and abs(b.p_law_change_24h) >= DIGEST_MIN_MOVE
        hearing = b.next_hearing if b.next_hearing and b.next_hearing.date == tomorrow else None
        reasons = [
            r
            for r, on in (("stage_change", acted), ("moved", moved), ("hearing_tomorrow", hearing))
            if on
        ]
        if reasons:
            items.append(
                wc.DigestItem(
                    bill_number=b.bill_number,
                    title_short=b.title_short,
                    status=b.status,
                    stage_label=b.stage_label,
                    p_law=b.p_law,
                    change_24h=b.p_law_change_24h,
                    reasons=reasons,
                    event=wc.LatestAction(date=acted[-1].date, text=acted[-1].text)
                    if acted
                    else None,
                    hearing=hearing,
                )
            )
    items.sort(key=lambda i: bill_sort_key(i.bill_number))
    return wc.Digest(
        schema_version=wc.SCHEMA_VERSION,
        generated_at_utc=now,
        digest_date=as_of,
        hearings_for=tomorrow,
        min_move=DIGEST_MIN_MOVE,
        items=items,
    )


def change_24h(trajectory: list, as_of: dt.date) -> float | None:
    """Today's forecast minus yesterday's, both from the trajectory, or None when either day has
    no forecast. Before day 1 the forecasts are weekly, so there is no 24-hour change; the site
    never shows a longer change under that name."""
    days = {dt.date.fromisoformat(d) if isinstance(d, str) else d: p for d, p in trajectory}
    today, before = days.get(as_of), days.get(as_of - dt.timedelta(days=1))
    return None if today is None or before is None else today - before


def session_clock(dates: dict, today: dt.date) -> wc.SessionClock:
    """Calendar days, as the spine counts session_day: day 1 is the opening day."""
    return wc.SessionClock(
        today=today,
        session_day=(today - dates["day_1"]).days + 1,
        scheduled_length_days=dates["scheduled_length_days"],
        days_to_crossover=(dates["crossover_date"] - today).days,
        days_to_adjournment=(dates["adjournment_date"] - today).days,
    )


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


# ---------------------------------------------------------------- committees and legislators
MIN_BILLS_TO_RANK = 10  # owner, 2026-12-23: members with fewer bills are listed, not ranked
COMMITTEE_SEASON_COLS = list(wc.CommitteeSeason.model_fields)
MEMBER_SEASON_COLS = list(wc.MemberSeason.model_fields)


def committee_slug(family_key: str) -> str:
    """'S:Finance and Appropriations' -> 'senate-finance-and-appropriations'."""
    chamber, name = family_key.split(":", 1)
    words = "".join(c if c.isalnum() else " " for c in name.lower()).split()
    return f"{CHAMBERS[chamber].lower()}-{'-'.join(words)}"


def comparison_year(con: duckdb.DuckDBPyConnection, session_code: str) -> int | None:
    """The last closed session of the same length: odd years are short sessions, even long."""
    return con.execute(
        """SELECT max(p.session_year) FROM dim_session AS p, dim_session AS c
           WHERE c.session_code = ? AND p.session_year < c.session_year
             AND p.session_year % 2 = c.session_year % 2""",
        [session_code],
    ).fetchone()[0]


def _rows(con: duckdb.DuckDBPyConnection, sql: str, params: list) -> list[dict]:
    cur = con.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def _committee_season(r: dict) -> wc.CommitteeSeason:
    return wc.CommitteeSeason(**{c: r[c] for c in COMMITTEE_SEASON_COLS})


def committee_payloads(
    con: duckdb.DuckDBPyConnection,
    session_code: str,
    now: dt.datetime,
    in_committee: dict[str, list[wc.BillRef]],
) -> dict[str, wc.Contract]:
    """committees.json and committees/{id}.json from mart_committee_bi, values as stored."""
    year = int(session_code[:4])
    comp = comparison_year(con, session_code)
    rows = _rows(con, f"""
        SELECT m.committee_family_key, m.committee_family, m.chamber, m.is_money_committee,
               m.is_live_session, m.n_open_now, m.next_deadline, m.days_to_next_deadline,
               {', '.join('m.' + c for c in COMMITTEE_SEASON_COLS)}
        FROM mart_committee_bi AS m
        WHERE m.session_year <= ?
        ORDER BY m.committee_family_key, m.session_year""", [year])  # fmt: skip
    fams: dict[str, list[dict]] = {}
    for r in rows:
        fams.setdefault(r["committee_family_key"], []).append(r)
    out: dict[str, wc.Contract] = {}
    summaries = []
    for fam, rs in fams.items():
        live = next((r for r in rs if r["is_live_session"]), None)
        closed = [r for r in rs if not r["is_live_session"]]
        if live is None and not any(r["session_year"] == comp for r in closed):
            continue  # a committee that no longer exists: neither this session nor the last
        last = rs[-1]
        now_row = None
        if live is not None:
            now_row = wc.CommitteeNow(
                n_open_now=live["n_open_now"],
                next_deadline=live["next_deadline"],
                days_to_next_deadline=live["days_to_next_deadline"],
            )
        summary = wc.CommitteeSummary(
            id=committee_slug(fam), family_key=fam, name=last["committee_family"],
            chamber=CHAMBERS[last["chamber"]], is_money_committee=last["is_money_committee"],
            now=now_row,
            comparison=next((_committee_season(r) for r in closed if r["session_year"] == comp),
                            None),
        )  # fmt: skip
        summaries.append(summary)
        out[f"committees/{summary.id}.json"] = wc.CommitteeDetail(
            **summary.model_dump(), schema_version=wc.SCHEMA_VERSION, generated_at_utc=now,
            seasons=[_committee_season(r) for r in closed], bills=in_committee.get(fam, []),
        )  # fmt: skip
    out["committees.json"] = wc.Committees(
        schema_version=wc.SCHEMA_VERSION, generated_at_utc=now, session_year=year,
        comparison_year=comp, committees=sorted(summaries, key=lambda c: (c.chamber, c.name)),
    )  # fmt: skip
    return out


def legislator_payloads(
    con: duckdb.DuckDBPyConnection,
    session_code: str,
    now: dt.datetime,
    sponsored: dict[str, list[wc.BillRef]],
) -> dict[str, wc.Contract]:
    """legislators.json and legislators/{id}.json from mart_legislator_bi, values as stored.
    The members are those of the live session (dim_member); their history is every closed
    session they served in. The comparison is the latest closed session of any length (D-59):
    the 2027 House was elected in 2025 and first sat in 2026, and each rate is shown beside its
    own session's chamber median, so a long session's higher rates do not mislead."""
    year = int(session_code[:4])
    comp = year - 1
    members = _rows(con, """
        SELECT d.person_key, d.person_name, d.chamber, d.party, d.district,
               coalesce(m.n_bills, 0) AS n_bills_now
        FROM dim_member AS d
        LEFT JOIN mart_legislator_bi AS m USING (session_code, person_key)
        WHERE d.session_code = ?
        ORDER BY d.person_key""", [session_code])  # fmt: skip
    # The mart is keyed by session_code; regular sessions only (type 1), the year from the code.
    cols = ", ".join("m." + c for c in MEMBER_SEASON_COLS if c != "session_year")
    history = _rows(con, f"""
        SELECT m.person_key, CAST(left(m.session_code, 4) AS INTEGER) AS session_year, {cols}
        FROM mart_legislator_bi AS m
        WHERE right(m.session_code, 1) = '1'
          AND CAST(left(m.session_code, 4) AS INTEGER) < ? AND list_contains(?, m.person_key)
        ORDER BY m.person_key, m.session_code""",
        [year, [r["person_key"] for r in members]])  # fmt: skip
    seasons: dict[str, list[wc.MemberSeason]] = {}
    for r in history:
        r = {**r, "chamber": CHAMBERS[r["chamber"]]}
        seasons.setdefault(r["person_key"], []).append(
            wc.MemberSeason(**{c: r[c] for c in MEMBER_SEASON_COLS})
        )
    out: dict[str, wc.Contract] = {}
    summaries = []
    for r in members:
        key = member_slug(str(r["person_key"]))
        past = seasons.get(r["person_key"], [])
        summary = wc.MemberSummary(
            id=key, person_key=str(r["person_key"]), name=r["person_name"],
            chamber=CHAMBERS[r["chamber"]], party=r["party"],
            district=r["district"], n_bills_now=r["n_bills_now"],
            comparison=next((x for x in past if x.session_year == comp), None),
        )  # fmt: skip
        summaries.append(summary)
        out[f"legislators/{key}.json"] = wc.MemberDetail(
            **summary.model_dump(), schema_version=wc.SCHEMA_VERSION, generated_at_utc=now,
            seasons=past, bills=sponsored.get(key, []),
        )  # fmt: skip
    out["legislators.json"] = wc.Legislators(
        schema_version=wc.SCHEMA_VERSION, generated_at_utc=now, session_year=year,
        comparison_year=comp, min_bills_to_rank=MIN_BILLS_TO_RANK,
        members=sorted(summaries, key=lambda m: (m.chamber, m.name)),
    )  # fmt: skip
    return out


def member_slug(person_key: str) -> str:
    """'16765' -> '16765'; 'lis:H0408' (no LegiScan id) -> 'lis-h0408'."""
    return person_key.lower().replace(":", "-")


def chief_patrons(con: duckdb.DuckDBPyConnection, session_code: str) -> dict[str, str]:
    """bill_key -> the filing chief patron's person_key (dim_bill, D-42)."""
    return dict(con.execute(
        """SELECT bill_key, chief_patron_id FROM dim_bill
           WHERE session_code = ? AND is_in_scope AND chief_patron_id IS NOT NULL""",
        [session_code]).fetchall())  # fmt: skip


# ---------------------------------------------------------------- the download
DOWNLOAD_COLUMNS = [
    "bill_number",
    "title",
    "chamber",
    "chief_patron",
    "patron_party",
    "status",
    "stage",
    "stage_label",
    "p_law",
    "tier",
    "p_law_change_24h",
    "is_carryover",
    "latest_action_date",
    "model_version",
    "generated_at_utc",
    "lis_url",
]


def fmt_p(p: float | None) -> str:
    """A probability as the snapshot and the download store it: 6 decimals, empty if none."""
    return "" if p is None else f"{p:.6f}"


def download_csv(payloads: dict[str, wc.Contract]) -> str:
    """bill_odds_<year>_forecasts.csv: one row per bill, from the same payloads as the site."""
    index: wc.BillIndex = payloads["bills/index.json"]  # type: ignore[assignment]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(DOWNLOAD_COLUMNS)
    for r in sorted(index.bills, key=lambda r: bill_sort_key(r.bill_number)):
        b: wc.BillDetail = payloads[f"bills/{r.bill_number}.json"]  # type: ignore[assignment]
        w.writerow([r.bill_number, r.title_short, r.chamber, r.patron_name or "",
                    r.patron_party or "", r.status, r.stage, r.stage_label, fmt_p(r.p_law),
                    r.tier or "", fmt_p(r.p_law_change_24h), str(r.is_carryover).lower(),
                    r.updated_at.isoformat(), index.model_version,
                    index.generated_at_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), b.lis_url])  # fmt: skip
    return buf.getvalue()


def download_path(session_code: str) -> str:
    return f"downloads/bill_odds_{session_code[:4]}_forecasts.csv"


# ---------------------------------------------------------------- building
def bills_only_notice(path: Path = SITE_YAML) -> str:
    """The owner's label for forecasts whose as-of day Bills.csv set (D-58 option B, D-60)."""
    return yaml.safe_load(path.read_text())["publish"]["bills_only_notice"]


def bill_sort_key(number: str) -> tuple[str, int]:
    """HB2 before HB10: chamber prefix, then the number as a number."""
    return number[:2], int(number[2:])


def build_payloads(
    con: duckdb.DuckDBPyConnection,
    scores: dict,
    now: dt.datetime,
    run_started: dt.datetime,
    preview: wc.Preview | None = None,
    data_notice: str | None = None,
    stale_after_minutes: int | None = None,
    pipeline_lag: dict | None = None,
    stages: list[dict] | None = None,
    tables: list[tuple[str, int]] | None = None,
    history: list[dict] | None = None,
) -> dict[str, wc.Contract]:
    """Every file of the site's data tree, as {relative path: model}. `data_notice` is the
    D-58 option B label (`bills_only_notice` in config/site.yaml) when Bills.csv set the day.

    `scores["scores"]` holds one entry per bill: bill_key, status, current_stage, p_law and
    trajectory. A staged model adds stage_probabilities ({"p1".."p4"}), drivers ({"up", "down"},
    each a list of {group, effect, text}) and forecast_as_of; a bill the scorer found past its
    deadline has status "past_deadline". The baseline has none of these, and its pages show
    them as unknown (null).
    """
    session_code, model_version = scores["session_code"], scores["model_version"]
    as_of = dt.date.fromisoformat(scores["as_of"])
    today = eastern_date(now)
    info = bill_rows(con, session_code, as_of)
    pats = patrons(con, session_code)
    sums = summaries(con, session_code)
    comms = current_committee_keys(con, session_code, as_of)
    records = committee_records(con, session_code)
    comps = companions(con, session_code)
    events = bill_events(con, session_code, as_of)
    hearings = next_hearings(con, session_code, today)
    dates = session_dates(con, session_code)
    stuck = [s["bill_key"] for s in scores["scores"] if s["status"] == "past_deadline"]
    passed = deadline_passed(con, session_code, as_of, stuck)

    payloads: dict[str, wc.Contract] = {}
    rows, movers, new_bills = [], [], []
    for s in scores["scores"]:
        b = info[s["bill_key"]]
        status, p = s["status"], s["p_law"]
        awaiting = passed.get(s["bill_key"])
        if status == "failed":
            awaiting = awaiting_record(b, today, dates["final_outcomes_settled"])
        if awaiting is not None:
            status, p = "awaiting_record", None
        stage = 4 if status == "enacted" else s["current_stage"]
        change = change_24h(s["trajectory"], as_of) if p is not None else None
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
            p_law_change_24h=change,
        )
        rows.append(row)
        outcome = None
        if status not in ("open", "awaiting_record"):
            outcome = wc.Outcome(
                status=status,
                date=b["resolution_date"],
                reason=b["resolution_reason"],
                chapter_number=b["chapter_number"],
                incorporated_into=b["incorporated_into"],
            )
        forecast = p is not None
        committee, family = (
            comms.get(s["bill_key"], (None, None)) if status == "open" else (None, None)
        )
        stage_p, drivers = s.get("stage_probabilities"), s.get("drivers")
        payloads[f"bills/{row.bill_number}.json"] = wc.BillDetail(
            **row.model_dump(),
            schema_version=wc.SCHEMA_VERSION,
            model_version=model_version,
            generated_at_utc=now,
            title_full=b["title_full"],
            lis_url=f"https://lis.virginia.gov/bill-details/{session_code}/{row.bill_number}",
            summaries=sums.get(s["bill_key"], wc.Summaries(introduced=None, latest=None)),
            patrons=pats.get(s["bill_key"], []),
            committee=committee,
            next_hearing=hearings.get(s["bill_key"]) if status == "open" else None,
            committee_record=records.get(family) if committee else None,
            companions=comps.get(s["bill_key"], []),
            events=events.get(s["bill_key"], []),
            forecast_as_of=s.get("forecast_as_of") if forecast else None,
            stage_probabilities=wc.StageProbabilities(**stage_p) if forecast and stage_p else None,
            trajectory=[wc.TrajectoryPoint(date=d, p_law=v) for d, v in s["trajectory"]],
            drivers=(
                wc.Drivers(up=drivers["up"], down=drivers["down"], note=DRIVERS_NOTE)
                if forecast and drivers
                else None
            ),  # fmt: skip
            awaiting=awaiting,
            outcome=outcome,
        )
        last = b["last_action_text"]
        if change is not None and abs(change) >= MOVER_MIN_CHANGE:
            movers.append(wc.Mover(
                bill_number=row.bill_number, title_short=row.title_short, p_law=p,
                change_24h=change,
                latest_action=(wc.LatestAction(date=b["updated_at"], text=last) if last
                               else None)))  # fmt: skip
        if b["first_seen"] and b["first_seen"] > as_of - dt.timedelta(days=NEW_BILL_DAYS):
            new_bills.append(wc.NewBill(bill_number=row.bill_number, title_short=row.title_short,
                                        first_seen=b["first_seen"], p_law=p))  # fmt: skip
    by_key = {s["bill_key"]: r for s, r in zip(scores["scores"], rows, strict=True)}
    ref = {k: wc.BillRef(bill_number=r.bill_number, title_short=r.title_short, status=r.status,
                         p_law=r.p_law) for k, r in by_key.items()}  # fmt: skip
    in_committee: dict[str, list[wc.BillRef]] = {}
    for k, (_, fam) in comms.items():
        if k in ref and ref[k].status == "open":
            in_committee.setdefault(fam, []).append(ref[k])
    sponsored: dict[str, list[wc.BillRef]] = {}
    for k, person in chief_patrons(con, session_code).items():
        if k in ref:
            sponsored.setdefault(member_slug(str(person)), []).append(ref[k])

    def by_chance(b: wc.BillRef) -> tuple:
        return (-(b.p_law if b.p_law is not None else -1), bill_sort_key(b.bill_number))

    payloads.update(
        committee_payloads(
            con, session_code, now, {f: sorted(v, key=by_chance) for f, v in in_committee.items()}
        )
    )
    payloads.update(
        legislator_payloads(
            con, session_code, now, {p: sorted(v, key=by_chance) for p, v in sponsored.items()}
        )
    )
    # The email digest of the day (D-15), from the bill pages above.
    payloads[f"digest/{as_of.isoformat()}.json"] = digest_payload(
        payloads, as_of, today + dt.timedelta(days=1), now
    )
    # Accuracy numbers, copied from the committed reports (model/scorecard.py).
    payloads["scorecard.json"] = scorecard.build(now)
    payloads["home.json"] = wc.Home(
        schema_version=wc.SCHEMA_VERSION,
        generated_at_utc=now,
        movers=sorted(movers, key=lambda m: (-abs(m.change_24h), bill_sort_key(m.bill_number)))[
            :MOVERS_MAX
        ],
        docket_date=today,
        on_docket=[
            wc.DocketItem(
                bill_number=by_key[k].bill_number,
                title_short=by_key[k].title_short,
                committee=c,
                p_law=by_key[k].p_law,
            )
            for k, c in docket_on(con, session_code, today)
            if k in by_key
        ],  # fmt: skip
        new_since=as_of - dt.timedelta(days=NEW_BILL_DAYS - 1),
        new_bills=sorted(
            new_bills, key=lambda n: (-n.first_seen.toordinal(), bill_sort_key(n.bill_number))
        ),  # fmt: skip
    )
    payloads["bills/index.json"] = wc.BillIndex(
        schema_version=wc.SCHEMA_VERSION,
        generated_at_utc=now,
        model_version=model_version,
        session_code=session_code,
        bills=rows,
    )
    counts = {k: sum(r.status == k for r in rows) for k in wc.Counts.model_fields if k != "bills"}
    csv_text = download_csv(payloads)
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
        session_clock=session_clock(dates, today),
        counts=wc.Counts(bills=len(rows), **counts),
        preview=preview,
        data_notice=data_notice,
        download=wc.Download(
            path=download_path(session_code),
            sha256=hashlib.sha256(csv_text.encode()).hexdigest(),
            bytes=len(csv_text.encode()),
            rows=len(rows),
        ),
        site=wc.Site(
            name=site["site"]["name"],
            url=site["site"]["url"],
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
        stale_after_minutes=stale_after_minutes or int(site["publish"]["stale_after_minutes"]),
        lis_files=lis_files(session_code, now),
        pipeline_lag=wc.PipelineLag(**pipeline_lag) if pipeline_lag else None,
        overdue_records=overdue_records(payloads, today),
        # D-66: this run's own step times, rows and the 7-day history; empty when not measured
        stages=[wc.StageTime(**x) for x in stages or []],
        tables=[wc.TableRows(table=t, rows=n) for t, n in tables or []],
        history=[wc.RunDay(**x) for x in history or []],
    )
    return payloads


def overdue_records(payloads: dict[str, wc.Contract], today: dt.date) -> list[wc.OverdueRecord]:
    """Bills awaiting the record of the governor's action OVERDUE_DAYS or more after the
    deadline: LIS is usually days behind, not weeks, so these need a person to look them up."""
    out = []
    for model in payloads.values():
        a = getattr(model, "awaiting", None)
        if (
            a is not None
            and a.deadline == "governor"
            and (today - a.deadline_date).days >= OVERDUE_DAYS
        ):
            days = (today - a.deadline_date).days
            out.append(
                wc.OverdueRecord(
                    bill_number=model.bill_number, deadline_date=a.deadline_date, days_past=days
                )
            )
    if out:
        log.warning("event=overdue_records n=%d bills=%s", len(out), [o.bill_number for o in out])
    return sorted(out, key=lambda o: bill_sort_key(o.bill_number))


def schema_name(rel_path: str) -> str:
    """Which contract a file of the tree follows."""
    fixed = {
        "meta.json": "meta",
        "status.json": "status",
        "bills/index.json": "bills_index",
        "home.json": "home",
        "committees.json": "committees",
        "legislators.json": "legislators",
        "scorecard.json": "scorecard",
    }
    if rel_path in fixed:
        return fixed[rel_path]
    prefix = rel_path.split("/", 1)[0]
    return {
        "committees": "committee",
        "legislators": "legislator",
        "bills": "bill",
        "digest": "digest",
    }[prefix]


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
def stage_tree(
    payloads: dict[str, wc.Contract],
    staging: Path,
    check: Callable[[Path], None] | None = None,
) -> Path:
    """Validate every file against its schema and write the tree to `staging` (replaced if it
    exists), then run `check` on it (the reconciliation, model/reconcile.py). Nothing live is
    touched: the production pipeline writes its snapshot between this and `swap_in`."""
    checks = validators()
    if staging.exists():
        shutil.rmtree(staging)
    for rel, model in sorted(payloads.items()):
        text = serialize(model)
        # Second check, against the committed schema file (the first was the pydantic model).
        checks[schema_name(rel)].validate(json.loads(text))
        out = staging / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text)
    meta = payloads.get("meta.json")
    if isinstance(meta, wc.Meta):  # the download, written beside the JSON it was made from
        out = staging / meta.download.path
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(download_csv(payloads))
    if check is not None:
        check(staging)
    return staging


def swap_in(staging: Path, target: Path = WEB_DATA) -> None:
    """Replace `target` with the staged tree (two renames, so a reader sees one or the other)."""
    old = target.with_name(target.name + ".old")
    if old.exists():
        shutil.rmtree(old)
    if target.exists():
        target.rename(old)
    staging.rename(target)
    if old.exists():
        shutil.rmtree(old)


def write_tree(
    payloads: dict[str, wc.Contract],
    target: Path = WEB_DATA,
    check: Callable[[Path], None] | None = None,
) -> None:
    """Validate, write beside the target, check, then swap. A failed check raises before the
    swap, so the live tree stays as it was (invariant 9)."""
    swap_in(stage_tree(payloads, target.with_name(target.name + ".staging"), check), target)


def snapshot_probabilities(payloads: dict[str, wc.Contract]) -> dict[str, str]:
    """bill_number -> p_law exactly as the snapshot file stores it, for the reconciliation."""
    index: wc.BillIndex = payloads["bills/index.json"]  # type: ignore[assignment]
    return {r.bill_number: fmt_p(r.p_law) for r in index.bills}


def write_snapshot(payloads: dict[str, wc.Contract], now: dt.datetime) -> Path:
    """The compact D-09 snapshot: one row per bill, gzipped, plus a hash-chained manifest."""
    index: wc.BillIndex = payloads["bills/index.json"]  # type: ignore[assignment]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["bill_number", "status", "stage", "p_law"])
    for r in sorted(index.bills, key=lambda r: r.bill_number):
        w.writerow([r.bill_number, r.status, r.stage, fmt_p(r.p_law)])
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
        snapshot = snapshot_probabilities(payloads)
        # The reconciliation reads the staged tree back; a difference stops the swap.
        write_tree(payloads, check=lambda staged: reconcile.check(staged, con, snapshot))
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
