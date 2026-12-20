"""The source registry: every place we download from, declared in one list (Phase 1, D-33).

No URL appears anywhere else in the code. A module that needs a file asks this registry for a
`SourceFile`, which carries the URL, the canonical file name and the source era.

How LIS structures its files
----------------------------
LIS publishes one folder per session, and each folder holds up to 17 flat CSV files: Bills (one
row per bill, with its *current* status), History (one row per action, the event log), Vote (one
line per roll call: the vote id followed by member/vote pairs), Sponsors, Members, Committees,
dockets, summaries and so on. A session folder is named by year and session type: the blob uses
`20271` (2027, regular session), the legacy host `271`-style codes (`231` = 2023 regular).

Two hosts, two eras (docs/RECON.md, "Availability"):
* **LIS blob** (`lis_blob`), the new system, serves 2024 onward. Its file names are case-sensitive
  and the spelling differs by file (`BILLS.CSV` but `Sponsors.csv`), so each file's served name is
  recorded below rather than derived.
* **Legacy LIS** (`lis_legacy`) still serves 2022-2024 and no longer changes. We use it for 2023
  (the only copy) and 2024 (D-21: the blob copy of 2024 is a lossy re-export).

Why History lags the other files
--------------------------------
LIS rebuilds History.csv nightly at best, while the other files refresh hourly during session. In
practice no session's History has been rebuilt since 2026-07-30 (D-23), so today's committee votes
and floor passages show up first as changes to Bills.csv (`Last_*_action`), Vote.csv and the
dockets. That is why the live session's state files are fetched hourly and every version is kept
(`LIVE_VERSIONED_FILES` below): Phase 2 derives provisional events from those versions until
History catches up. History's own cadence is recorded as `NIGHTLY`.

Why 2016-2022 come from LegiScan
--------------------------------
Neither LIS host has any file before 2022 (RECON, Availability), and the Internet Archive holds
none either. Training on 2016 onward therefore needs a second source: LegiScan's per-session
datasets (CC BY 4.0). The owner chose this in D-05 (Option B). LegiScan also covers 2023 and 2024,
where we already have LIS; those two sessions are downloaded only for the overlap check (D-28),
which runs both sources through the same label code and requires them to agree bill by bill
before any model trains on LegiScan sessions. LegiScan is also the party source for members in
every session (D-25), which is why the 2027 dataset is fetched for its people records.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from ingest.settings import load_yaml


class Era(StrEnum):
    """Which system produced a file. Each era has its own contracts and date parser."""

    LIS_BLOB = "lis_blob"
    LIS_LEGACY = "lis_legacy"
    LEGISCAN = "legiscan"


class Cadence(StrEnum):
    HOURLY = "hourly"  # LIS blob files during session (the LIS terms' own limit)
    NIGHTLY = "nightly"  # LIS History is regenerated nightly (when it is regenerated at all, D-23)
    FROZEN = "frozen"  # closed sessions: fetched once by the backfill
    WEEKLY = "weekly"  # the live LegiScan dataset, for 2027 people records (D-28 note)


# --- LIS ----------------------------------------------------------------------------------------

BLOB_URL = "https://lis.blob.core.windows.net/lisfiles/{session_code}/{served_name}"
LEGACY_URL = "https://legacylis.virginia.gov/SiteInformation/csv/{legacy_code}/{served_name}"

# Canonical file name -> the exact name each host serves (RECON, "File-name spelling on the blob").
# The blob is case-sensitive; the legacy host (IIS) is not, so we use the names its index links.
BLOB_FILES: dict[str, str] = {
    "Bills": "BILLS.CSV",
    "History": "HISTORY.CSV",
    "Vote": "VOTE.CSV",
    "Docket": "DOCKET.CSV",
    "Subdocket": "SUBDOCKET.CSV",
    "Amendments": "Amendments.csv",
    "CommitteeMembers": "CommitteeMembers.csv",
    "Committees": "Committees.csv",
    "FiscalImpactStatements": "FiscalImpactStatements.csv",
    "Members": "Members.csv",
    "Sponsors": "Sponsors.csv",
    "SubCommitteeMembers": "SubCommitteeMembers.csv",
    "Summaries": "Summaries.csv",
    "VoteStatements": "VoteStatements.csv",
}
LEGACY_FILES: dict[str, str] = {
    "Amendments": "Amendments.csv",
    "Bills": "Bills.csv",
    "CiBillSubjects": "CiBillSubjects.csv",
    "CiParentChildSubjects": "CiParentChildSubjects.csv",
    "CommitteeMembers": "CommitteeMembers.csv",
    "Committees": "Committees.csv",
    "Docket": "Docket.csv",
    "FiscalImpactStatements": "Fiscalimpactstatements.csv",
    "History": "History.csv",
    "Members": "Members.csv",
    "Section": "Section.csv",
    "Sponsors": "Sponsors.csv",
    "SubCommitteeMembers": "SubCommitteeMembers.csv",
    "Subdocket": "Subdocket.csv",
    "Summaries": "Summaries.csv",
    "Vote": "Vote.csv",
    "VoteStatements": "VoteStatements.csv",
}

# Files LIS has not published yet for a live session. A 404 for these is "not yet", not an error.
# RECON found 20271 without Docket, Subdocket, FiscalImpactStatements and VoteStatements; they are
# expected once session starts.
OPTIONAL_LIVE_FILES = {"Docket", "Subdocket", "FiscalImpactStatements", "VoteStatements"}

# Live-session files whose every distinct version is kept in bronze, not only the newest
# (D-34.4). These are the files that change during the day and describe what has happened
# *today*: the bill's current status, roll calls, committee dockets, patrons and summaries.
# History.csv is regenerated only nightly (when at all, D-23), so Phase 2 derives same-day
# "provisional" events by comparing consecutive versions of these files. Keeping them also
# means that after the session we own a true point-in-time record of the 2027 session.
LIVE_VERSIONED_FILES = {"Bills", "Vote", "Docket", "Subdocket", "Sponsors", "Summaries"}

# Sessions whose hourly versions were archived while they were live. Fixed, not derived from
# config's live session: when 2028 becomes live, 2027's version history must not collapse to its
# newest file. Add each new live session here before it opens; never remove one.
VERSIONED_SESSIONS = frozenset({"20271"})


def keeps_all_versions(session_code: str, file: str) -> bool:
    """True when bronze keeps every version of this file (D-34.4)."""
    return session_code in VERSIONED_SESSIONS and file in LIVE_VERSIONED_FILES


# Which LIS sessions we ingest, and from which host (D-05 Option B, D-21).
# 2024 Special Session I (20242) and 2026 Special Session I (20262) are not in the D-05 table: they
# hold budget bills (out of scope, invariant 3), four new 2026 SBs filed after the 2027 scope was
# set, and no regular-session continuations that a label depends on.
LIS_SESSIONS: dict[str, Era] = {
    "20231": Era.LIS_LEGACY,
    "20241": Era.LIS_LEGACY,
    "20251": Era.LIS_BLOB,
    "20261": Era.LIS_BLOB,
    "20271": Era.LIS_BLOB,
}


@dataclass(frozen=True)
class SourceFile:
    """One downloadable file: what it is, where it lives and how often it changes."""

    era: Era
    session_code: str
    file: str  # canonical name, e.g. "Bills"; also the archive folder name
    url: str
    cadence: Cadence
    optional: bool  # a 404 is expected and not a failure

    @property
    def key(self) -> str:
        return f"{self.session_code}/{self.file}"


def live_session() -> str:
    """The live session code, from config/splits.yaml (`live_session: 2027` -> "20271")."""
    return f"{load_yaml('splits')['live_session']}1"


def legacy_code(session_code: str) -> str:
    """Legacy folder name: `20231` -> `231` (two-digit year plus session type)."""
    return session_code[2:4] + session_code[4]


def lis_files(session_code: str, files: list[str] | None = None) -> list[SourceFile]:
    """Every LIS file in scope for a session, optionally restricted to some canonical names."""
    if session_code not in LIS_SESSIONS:
        raise KeyError(f"session {session_code} is not an LIS session in scope (D-05)")
    era = LIS_SESSIONS[session_code]
    names = BLOB_FILES if era is Era.LIS_BLOB else LEGACY_FILES
    unknown = set(files or []) - set(names)
    if unknown:
        raise KeyError(f"unknown file(s) for {era}: {sorted(unknown)}; known: {sorted(names)}")
    live = session_code == live_session()
    out = []
    for file, served in names.items():
        if files and file not in files:
            continue
        if era is Era.LIS_BLOB:
            url = BLOB_URL.format(session_code=session_code, served_name=served)
        else:
            url = LEGACY_URL.format(legacy_code=legacy_code(session_code), served_name=served)
        if not live:
            cadence = Cadence.FROZEN
        else:
            cadence = Cadence.NIGHTLY if file == "History" else Cadence.HOURLY
        out.append(
            SourceFile(
                era=era,
                session_code=session_code,
                file=file,
                url=url,
                cadence=cadence,
                optional=live and file in OPTIONAL_LIVE_FILES,
            )
        )
    return out


# --- LegiScan -----------------------------------------------------------------------------------

LEGISCAN_API = "https://api.legiscan.com/"
LEGISCAN_STATE = "VA"


@dataclass(frozen=True)
class LegiScanSession:
    """How one of our session codes is found in LegiScan's dataset list.

    LegiScan identifies sessions by its own `session_id`, which we never hardcode: the mapping
    is by year, the `special` flag and the session name, and `match_legiscan_sessions` checks
    that exactly one dataset fits each entry.
    """

    session_code: str
    year: int
    special: bool
    name_pattern: str  # a regex matched against the dataset's `session_name`
    role: str  # training | overlap_check | party_people | live_people


# The D-05 table. 2021 Special Session I (20212) is the second half of the 2021 session (same
# bill numbers); 2022 Special Session I (20222) holds the 47 bills continued from 2022 (D-27).
LEGISCAN_SESSIONS: list[LegiScanSession] = [
    *(
        LegiScanSession(f"{y}1", y, False, rf"^{y} Regular Session$", "training")
        for y in range(2016, 2023)
    ),
    LegiScanSession("20212", 2021, True, r"^2021 Special I$", "training"),
    LegiScanSession("20222", 2022, True, r"^2022 Special I$", "training"),
    LegiScanSession("20231", 2023, False, r"^2023 Regular Session$", "overlap_check"),
    LegiScanSession("20241", 2024, False, r"^2024 Regular Session$", "overlap_check"),
    # 2025 and 2026: people only, for member party (D-25: LegiScan party for every session).
    LegiScanSession("20251", 2025, False, r"^2025 Regular Session$", "party_people"),
    LegiScanSession("20261", 2026, False, r"^2026 Regular Session$", "party_people"),
    LegiScanSession("20271", 2027, False, r"^2027 Regular Session$", "live_people"),
]

# Sessions whose LegiScan dataset is loaded for its people records only.
LEGISCAN_PEOPLE_ONLY_ROLES = frozenset({"party_people", "live_people"})


class SessionMappingError(ValueError):
    """A LegiScan session we need is missing from the dataset list, or matches more than once."""


def legiscan_session_type(session_code: str) -> int:
    return int(session_code[4])


def match_legiscan_sessions(
    datasets: list[dict], wanted: list[LegiScanSession] | None = None
) -> dict[str, dict]:
    """Map each wanted session code to exactly one entry of LegiScan's dataset list.

    Fails loudly, listing every problem at once, when a session has no match or more than one,
    or when one dataset would serve two session codes. Matching on name *and* year *and* the
    special flag means a renamed session cannot silently land on the wrong year.
    """
    wanted = LEGISCAN_SESSIONS if wanted is None else wanted
    problems: list[str] = []
    out: dict[str, dict] = {}
    seen_codes: set[str] = set()
    for s in wanted:
        if s.session_code in seen_codes:
            problems.append(f"{s.session_code}: listed twice in the registry")
            continue
        seen_codes.add(s.session_code)
        hits = [
            d
            for d in datasets
            if int(d.get("year_start", -1)) == s.year
            and bool(int(d.get("special", 0))) == s.special
            and re.search(s.name_pattern, str(d.get("session_name", "")).strip())
        ]
        if not hits:
            problems.append(f"{s.session_code}: no dataset matches {s.name_pattern!r} ({s.year})")
        elif len(hits) > 1:
            names = [f"{h.get('session_id')}:{h.get('session_name')}" for h in hits]
            problems.append(f"{s.session_code}: ambiguous, {len(hits)} datasets match: {names}")
        else:
            out[s.session_code] = hits[0]
    by_id: dict[object, list[str]] = {}
    for code, d in out.items():
        by_id.setdefault(d.get("session_id"), []).append(code)
    for sid, codes in by_id.items():
        if len(codes) > 1:
            problems.append(f"session_id {sid} maps to several session codes: {codes}")
    if problems:
        raise SessionMappingError("LegiScan session mapping failed:\n  " + "\n  ".join(problems))
    return out
