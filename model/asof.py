"""The as-of date of a live forecast: the last day History.csv covers (D-50, amended).

    asof.resolve("20271", now_utc)                     # the rule
    asof.resolve("20271", now_utc, override=date(...)) # a dry run only

**The rule.** A forecast for day d uses only what was known by the end of d (invariant 1), and
training rows were built from final History. So live scoring waits for History: day d is
forecast only once History.csv was regenerated after d was over (D-50 option b).
- The regeneration time is History's `Last-Modified` header, recorded with every fetch in
  `data/raw/_manifest.jsonl`. The fetch time is never used instead: a file fetched today may
  have been written months ago, and the fetch time would make it look fresh.
- It is the Last-Modified of the file the warehouse holds: the History version in bronze that
  the build reads (the latest by fetch time), matched to its first successful (200) fetch by
  SHA-256. A newer download that was rejected, or not yet loaded, cannot move the date. When a
  response lacks the header the fetcher keeps the previous one, which is older, so that error
  can only make the file look staler, never fresher.
- A file written during the day does not cover that day. At or after 6 PM Eastern
  (`config/site.yaml`, `history_day_complete_hour_et`) it covers that Eastern date; earlier, only
  the day before. For example, Last-Modified 2026-07-30 01:00 UTC is 9:00 PM on Jul 29 Eastern,
  so History covers Jul 29.
- **Refusals (fail loud, invariant 9):** no History fetch for the session, a latest fetch
  without Last-Modified, or, without an override, a covered day more than
  `history_max_lag_days` before today (Eastern).

**Option B before History is regenerated (D-58, owner; built in Phase 5).** When History is
too old, `bills_only=True` lets a fresh Bills.csv set the as-of day, as long as History has
nothing to add: before the session, the open bills are new prefiled bills History does not
list yet, and their provisional events (Bills.csv, hourly) are all there is.
- Guards: only through `pipeline.bills_only_asof_until` in config/session_calendar.yaml (Jan 15,
  2027, owner); Bills.csv's loaded version must have a Last-Modified, covered by the same 6 PM
  rule, no more than `history_max_lag_days` old; and once the warehouse is built,
  `check_bills_only` refuses if History lists any bill that is open. Any refusal is option A:
  no new forecasts, the last good ones stay with the stale notice (invariant 9).
- The result says `source="bills"`; the site labels such forecasts (owner, D-60).

**Late floor sessions (D-50 open risk, owner).** On crossover day and the last days before
adjournment, a floor session can run past History's regeneration. If Bills.csv shows an action
dated the covered day in a version written after History's Last-Modified, History lacks it and
the rule would drop its provisional copy, so the covered day goes back one (`late_floor=True`).

**The override.** `--as-of` scores as of another day for a dry-run review. It never makes a
publishable forecast: the manifest records it, and `publishable` is false. History's coverage
still decides which provisional events are dropped (`history_cover_date`), because History
covers only the day it covers whatever date the review is scored as of.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import asdict, dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_JSONL = REPO_ROOT / "data" / "raw" / "_manifest.jsonl"
BRONZE_HISTORY = REPO_ROOT / "data" / "warehouse" / "bronze" / "history"
BRONZE_BILLS = REPO_ROOT / "data" / "warehouse" / "bronze" / "bills"
CALENDAR_YAML = REPO_ROOT / "config" / "session_calendar.yaml"
SITE_YAML = REPO_ROOT / "config" / "site.yaml"
EASTERN = ZoneInfo("America/New_York")


class AsOfError(RuntimeError):
    """No as-of date can be given: live scoring must stop (invariant 9)."""


@dataclass(frozen=True)
class AsOf:
    as_of: dt.date  # the day forecast (end-of-day knowledge)
    history_cover_date: dt.date  # the last day History covers; the provisional-events cut
    history_last_modified_utc: str
    override: bool
    publishable: bool
    lag_days: int  # today (Eastern) minus history_cover_date
    source: str = "history"  # "history" (D-50), "bills" (D-58 option B) or "override"
    bills_last_modified_utc: str | None = None  # set when Bills.csv set the day
    late_floor: bool = False  # the covered day went back one (late floor session guard)

    def to_json(self) -> dict:
        d = asdict(self)
        d["as_of"], d["history_cover_date"] = str(self.as_of), str(self.history_cover_date)
        return d


def freshness_config(path: Path = SITE_YAML) -> tuple[int, int]:
    """(history_day_complete_hour_et, history_max_lag_days) from config/site.yaml."""
    publish = yaml.safe_load(path.read_text())["publish"]
    return int(publish["history_day_complete_hour_et"]), int(publish["history_max_lag_days"])


def eastern_date(t: dt.datetime) -> dt.date:
    if t.tzinfo is None:
        raise ValueError("a naive datetime has no time zone; pass UTC")
    return t.astimezone(EASTERN).date()


def covered_date(last_modified_utc: dt.datetime, complete_hour: int) -> dt.date:
    """The last whole day a file written at `last_modified_utc` covers, in Eastern dates."""
    local = last_modified_utc.astimezone(EASTERN)
    return local.date() if local.hour >= complete_hour else local.date() - dt.timedelta(days=1)


def loaded_history_sha(session_code: str, bronze: Path = BRONZE_HISTORY) -> str:
    """SHA-256 of the History version the warehouse build reads for the session (the bronze
    part fetched last, as `stg_lis_history` picks it)."""
    import duckdb

    parts = bronze / f"session_code={session_code}"
    if not any(parts.glob("*.parquet")):
        raise AsOfError(f"no History.csv in bronze for session {session_code} ({parts})")
    rows = duckdb.sql(
        f"SELECT source_sha256 FROM read_parquet('{parts}/*.parquet') "
        "ORDER BY fetched_at_utc DESC LIMIT 1"
    ).fetchall()
    return rows[0][0]


def first_fetches(file: str, session_code: str, path: Path = MANIFEST_JSONL) -> dict[str, dict]:
    """SHA-256 -> the first successful (200) fetch of that version of an LIS file."""
    first: dict[str, dict] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            r = json.loads(line)
            ours = (
                r.get("file") == file
                and r.get("session_code") == session_code
                and r.get("status") == 200
                and r.get("sha256")
            )
            seen = first.get(r.get("sha256"))
            if ours and (seen is None or r["fetched_at_utc"] < seen["fetched_at_utc"]):
                first[r["sha256"]] = r
    return first


def file_last_modified(
    file: str, session_code: str, sha256: str, path: Path = MANIFEST_JSONL
) -> dt.datetime:
    """Last-Modified, in UTC, of the first successful fetch of the `file` version with this
    SHA-256: when LIS wrote the version the warehouse holds."""
    first = first_fetches(file, session_code, path).get(sha256)
    if first is None:
        raise AsOfError(
            f"no successful {file}.csv fetch of {session_code} with the SHA-256 the "
            f"warehouse holds ({sha256[:12]}) in {path}"
        )
    if not first.get("last_modified"):
        raise AsOfError(
            f"the {file}.csv fetch for {session_code} ({first['fetched_at_utc']}) "
            "has no Last-Modified; the fetch time is not used instead, so live "
            "scoring stops"
        )
    return parsedate_to_datetime(first["last_modified"]).astimezone(dt.UTC)


def history_last_modified(
    session_code: str, sha256: str, path: Path = MANIFEST_JSONL
) -> dt.datetime:
    """Last-Modified of the History file the warehouse holds (see `file_last_modified`)."""
    return file_last_modified("History", session_code, sha256, path)


def loaded_bills_sha(session_code: str, bronze: Path = BRONZE_BILLS) -> str:
    """SHA-256 of the latest Bills.csv version in bronze (the one provisional events end at)."""
    try:
        return loaded_history_sha(session_code, bronze)
    except AsOfError as exc:
        raise AsOfError(str(exc).replace("History.csv", "Bills.csv")) from None


def calendar_dates(session_code: str, path: Path = CALENDAR_YAML) -> dict:
    """The session's legislative dates and its pipeline dates (session_calendar.yaml)."""
    sess = yaml.safe_load(path.read_text())["sessions"][session_code]

    def day(v: dict) -> dt.date:
        return v.get("date") or dt.datetime.fromisoformat(str(v["datetime"])).date()

    out = {k: day(v) for k, v in (sess.get("dates") or {}).items()}
    out |= {k: day(v) for k, v in (sess.get("pipeline") or {}).items()}
    return out


LATE_FLOOR_DAYS_BEFORE_ADJOURNMENT = 3  # owner: "the last 3 days before adjournment"
# A late-floor day X is trusted only from a Bills.csv version written at or after this hour
# (Eastern) on X+1, and after History: LIS does not regenerate Bills overnight, so a run just
# after History is written cannot yet see a floor action entered after it (leakage audit,
# 2026-12-23). Until then the day stays X-1, so the as-of day never moves backward.
LATE_FLOOR_SETTLE_HOUR_ET = 6


def late_floor_days(dates: dict) -> set[dt.date]:
    """The day before crossover and crossover day, and adjournment day with the 3 days before
    it (a superset of either reading of "the last 3 days": the guard only ever moves the day
    back on evidence). The day before crossover is the forecast graded as crossover_eve, and
    the floor works late into that night too, so it is guarded like adjournment_eve (the
    launch audit, D-67)."""
    out = set()
    if "crossover" in dates:
        out |= {dates["crossover"] - dt.timedelta(days=1), dates["crossover"]}
    if "adjournment_sine_die" in dates:
        end = dates["adjournment_sine_die"]
        out |= {end - dt.timedelta(days=k) for k in range(LATE_FLOOR_DAYS_BEFORE_ADJOURNMENT + 1)}
    return out


def late_actions(
    session_code: str,
    day: dt.date,
    after_utc: dt.datetime,
    *,
    manifest: Path = MANIFEST_JSONL,
    bronze: Path = BRONZE_BILLS,
) -> int:
    """Actions dated `day` whose first Bills.csv version was written after `after_utc` (that
    version's Last-Modified; its fetch time when the header is missing, which is later, so the
    guard errs toward going back)."""
    return len(late_action_rows(session_code, day, after_utc, manifest=manifest, bronze=bronze))


def late_action_rows(
    session_code: str,
    day: dt.date,
    after_utc: dt.datetime,
    *,
    manifest: Path = MANIFEST_JSONL,
    bronze: Path = BRONZE_BILLS,
) -> list[dict]:
    """The actions `late_actions` counts, one dict each (bill, chamber marker, action text,
    when its first Bills.csv version was written), in a fixed order.

    Every run record lists them for the day History covers (D-66): History written at or after
    6 PM covers the day, so the build drops that day's provisional copies, and an action
    entered after History was written is in neither. Whether to widen the late floor is decided
    from these lists after the first session week."""
    import duckdb

    parts = bronze / f"session_code={session_code}"
    if not any(parts.glob("*.parquet")):
        return []
    lm = {
        sha: parsedate_to_datetime(r["last_modified"]).astimezone(dt.UTC)
        for sha, r in first_fetches("Bills", session_code, manifest).items()
        if r.get("last_modified")
    }
    markers = ("house", "senate", "conference", "governor")
    union = " UNION ALL ".join(
        f"SELECT trim(bill_id) AS b, '{m}' AS m, last_{m}_action_date AS d, "
        f"trim(last_{m}_action) AS t, source_sha256, fetched_at_utc "
        f"FROM read_parquet('{parts}/*.parquet')"
        for m in markers
    )
    rows = duckdb.sql(
        f"SELECT b, m, t, source_sha256, fetched_at_utc FROM ({union}) "
        f"WHERE d = DATE '{day}' AND nullif(t, '') IS NOT NULL"
    ).fetchall()
    first: dict[tuple, dt.datetime] = {}
    for b, m, t, sha, fetched in rows:
        if fetched.tzinfo is None:  # stored as UTC without a zone: never read as local time
            fetched = fetched.replace(tzinfo=dt.UTC)
        written = lm.get(sha, fetched.astimezone(dt.UTC))
        key = (b, m, t)
        first[key] = min(first.get(key, written), written)
    return [
        {
            "bill_number": b,
            "chamber": m,
            "action": t,
            "first_written_utc": w.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        for (b, m, t), w in sorted(first.items())
        if w > after_utc
    ]


def check_bills_only(con, session_code: str) -> None:
    """Option B's last guard, on the built as-of warehouse: History must list none of the bills
    that are open, so Bills.csv's provisional events are all there is to know about them."""
    listed = con.execute(
        """SELECT count(*) FROM label_bill_outcome AS o
           JOIN dim_bill AS b USING (bill_key)
           WHERE b.session_code = ? AND o.terminal_class = 'open'
             AND b.bill_number IN (SELECT DISTINCT bill_number FROM stg_lis_history
                                   WHERE session_code = ?)""",
        [session_code, session_code],
    ).fetchone()[0]
    if listed:
        raise AsOfError(
            f"History.csv lists {listed} open bills of {session_code}: Bills.csv alone cannot "
            "set the as-of day (D-58 option B); forecasts hold"
        )


def resolve(
    session_code: str,
    now_utc: dt.datetime,
    *,
    override: dt.date | None = None,
    dry_run: bool = False,
    bills_only: bool = False,
    manifest: Path = MANIFEST_JSONL,
    site_yaml: Path = SITE_YAML,
    calendar_yaml: Path = CALENDAR_YAML,
    history_sha: str | None = None,
    bills_sha: str | None = None,
    late=None,
) -> AsOf:
    """The as-of date for a run at `now_utc`, by the rule or (dry run only) an override.
    `history_sha` / `bills_sha` are the loaded files' SHA-256 (default: read from bronze);
    `late(day, after_utc)` counts late actions (default: `late_actions` on bronze)."""
    complete_hour, max_lag = freshness_config(site_yaml)
    sha = history_sha or loaded_history_sha(session_code)
    last_modified = history_last_modified(session_code, sha, manifest)
    cover = covered_date(last_modified, complete_hour)
    today = eastern_date(now_utc)
    lag = (today - cover).days
    stamp = last_modified.strftime("%Y-%m-%dT%H:%M:%SZ")
    if override is not None:
        if not dry_run:
            raise AsOfError("--as-of works only with --dry-run: an override is never published")
        if override > today:
            raise AsOfError(f"--as-of {override} is after today ({today}, Eastern)")
        return AsOf(
            override,
            min(cover, override),
            stamp,
            override=True,
            publishable=False,
            lag_days=lag,
            source="override",
        )
    dates = calendar_dates(session_code, calendar_yaml)
    if lag <= max_lag:
        if cover in late_floor_days(dates):
            late = late or (lambda d, t: late_actions(session_code, d, t, manifest=manifest))
            settle = dt.datetime.combine(
                cover + dt.timedelta(days=1), dt.time(LATE_FLOOR_SETTLE_HOUR_ET), EASTERN
            )
            try:
                blm = file_last_modified(
                    "Bills", session_code, bills_sha or loaded_bills_sha(session_code), manifest
                )
            except AsOfError:
                blm = None  # no dated Bills version: no evidence the day is complete
            settled = blm is not None and blm >= max(last_modified, settle)
            if not settled or late(cover, last_modified):
                back = cover - dt.timedelta(days=1)
                return AsOf(
                    back,
                    back,
                    stamp,
                    override=False,
                    publishable=True,
                    lag_days=(today - back).days,
                    late_floor=True,
                )
        return AsOf(cover, cover, stamp, override=False, publishable=True, lag_days=lag)
    stale = (
        f"History.csv for {session_code} covers {cover} (Last-Modified {stamp}), {lag} days "
        f"before today ({today}); the limit is {max_lag} (config/site.yaml "
        "history_max_lag_days)"
    )
    if not bills_only:
        raise AsOfError(stale)
    until = dates.get("bills_only_asof_until")
    if until is None or today > until:
        raise AsOfError(f"{stale}; option B (D-58) ended {until}, so forecasts hold")
    try:
        bsha = bills_sha or loaded_bills_sha(session_code)
        blm = file_last_modified("Bills", session_code, bsha, manifest)
    except AsOfError as exc:
        raise AsOfError(f"{stale}; option B (D-58) refused: {exc}") from None
    bcover = covered_date(blm, complete_hour)
    blag = (today - bcover).days
    bstamp = blm.strftime("%Y-%m-%dT%H:%M:%SZ")
    if blag > max_lag:
        raise AsOfError(
            f"{stale}; option B (D-58) refused: Bills.csv covers {bcover} "
            f"(Last-Modified {bstamp}), {blag} days old"
        )
    return AsOf(
        bcover,
        cover,
        stamp,
        override=False,
        publishable=True,
        lag_days=lag,
        source="bills",
        bills_last_modified_utc=bstamp,
    )
