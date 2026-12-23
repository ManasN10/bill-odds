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


def history_last_modified(
    session_code: str, sha256: str, path: Path = MANIFEST_JSONL
) -> dt.datetime:
    """Last-Modified, in UTC, of the first successful fetch of the History file with this
    SHA-256: the regeneration time of the file the warehouse holds."""
    first = None
    if path.exists():
        for line in path.read_text().splitlines():
            r = json.loads(line)
            ours = (r.get("file") == "History" and r.get("session_code") == session_code
                    and r.get("status") == 200 and r.get("sha256") == sha256)  # fmt: skip
            if ours and (first is None or r["fetched_at_utc"] < first["fetched_at_utc"]):
                first = r
    if first is None:
        raise AsOfError(f"no successful History.csv fetch of {session_code} with the SHA-256 the "
                        f"warehouse holds ({sha256[:12]}) in {path}")  # fmt: skip
    if not first.get("last_modified"):
        raise AsOfError(f"the History.csv fetch for {session_code} ({first['fetched_at_utc']}) "
                        "has no Last-Modified; the fetch time is not used instead, so live "
                        "scoring stops")  # fmt: skip
    return parsedate_to_datetime(first["last_modified"]).astimezone(dt.UTC)


def resolve(
    session_code: str,
    now_utc: dt.datetime,
    *,
    override: dt.date | None = None,
    dry_run: bool = False,
    manifest: Path = MANIFEST_JSONL,
    site_yaml: Path = SITE_YAML,
    history_sha: str | None = None,
) -> AsOf:
    """The as-of date for a run at `now_utc`, by the rule or (dry run only) an override.
    `history_sha` is the loaded History file's SHA-256 (default: read from bronze)."""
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
        return AsOf(override, min(cover, override), stamp, override=True, publishable=False,
                    lag_days=lag)  # fmt: skip
    if lag > max_lag:
        raise AsOfError(f"History.csv for {session_code} covers {cover} (Last-Modified {stamp}), "
                        f"{lag} days before today ({today}); the limit is {max_lag} "
                        "(config/site.yaml history_max_lag_days)")  # fmt: skip
    return AsOf(cover, cover, stamp, override=False, publishable=True, lag_days=lag)
