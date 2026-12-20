"""Command line for ingestion: fetch, validate, write bronze (Phase 1; D-33, D-34).

Usage:
    uv run python -m ingest.run --sessions 20271 [--files Bills,History] [--force] [--dry-run]
    uv run python -m ingest.run --live                   # the live session from config/splits.yaml
    uv run python -m ingest.run --backfill [--dry-run]   # every closed session in D-05
    uv run python -m ingest.run --legiscan-sessions 20271   # 2027 people records only
    uv run python -m ingest.run --legiscan-sessions 20251,20261   # 2025-2026 people (party, D-25)
    uv run python -m ingest.run --backfill --rebuild-bronze # rewrite bronze offline

What one run does, for every file in scope:
    1. fetch   a conditional GET; a new version is archived, an unchanged one is not (fetch.py)
    2. check   each archived version not yet validated is checked against its contract
    3. load    each validated version not yet in bronze is written to bronze

Every step looks at what is already done before acting, so a run can be stopped at any point and
simply started again. That is what makes the backfill resumable, and the hourly job safe.

Backfill. Closed sessions no longer change, so the backfill downloads each historical file once:
a file that already has an archived version is not requested again (`--force` refetches).

Live session. Every hourly run sends one conditional GET per file. For the files in
`sources.LIVE_VERSIONED_FILES`, every archived version is loaded into bronze, not only the newest
(D-34.4). A version that failed its contract fails every run while it is the newest version;
once a newer version replaces it, it is skipped (one info line per run), so one bad hour does not
fail every later run.

`--rebuild-bronze` sends no request. It rewrites the bronze partitions in scope from the
validated files, which is how a change to the bronze writer is applied to old data. Old parts are
removed only after their replacements are written, so a failed rebuild never leaves a table empty.

Exit codes: 0 success or unchanged, 2 contract violation, 3 fetch failure (or the lock was not
free in time). When both kinds of failure happen in one run, 2 wins: a broken contract needs a
person, a fetch failure may fix itself by the next hour.
"""

from __future__ import annotations

import argparse
import fcntl
import logging
import sys
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ingest import settings
from ingest.fetch import FetchError, PoliteClient, fetch_file, last_entry, read_manifest, redact
from ingest.legiscan import MissingKeyError, fetch_dataset, get_dataset_list
from ingest.sources import (
    LEGISCAN_PEOPLE_ONLY_ROLES,
    LEGISCAN_SESSIONS,
    LIS_SESSIONS,
    SessionMappingError,
    SourceFile,
    keeps_all_versions,
    lis_files,
    live_session,
    match_legiscan_sessions,
)
from ingest.to_parquet import (
    LEGISCAN_PEOPLE_ONLY,
    LEGISCAN_TABLES,
    part_path,
    partition_dir,
    write_legiscan_bronze,
    write_lis_bronze,
)
from ingest.validate import (
    EXIT_CONTRACT,
    SchemaContractError,
    load_contract,
    validate_file,
    validate_legiscan_dataset,
    validated_path,
    validation_status,
)

EXIT_FETCH = 3
log = logging.getLogger("ingest.run")


# --- The run report -----------------------------------------------------------------------------

# What happened to one file in one run. "unchanged" and "absent" are both quiet outcomes: the
# file is as it was at the last fetch (an optional live file that LIS has not published is
# "absent" every hour until it appears).
OUTCOMES = (
    "archived",  # a new version was downloaded and archived
    "unchanged",  # 304, or 200 with the same SHA-256 as the last version
    "absent",  # optional live file, still 404
    "skipped",  # backfill: already archived, not requested again
    "rebuilt",  # --rebuild-bronze: bronze rewritten from validated files
    "planned",  # --dry-run
    "fetch_failed",
    "contract_failed",
)


@dataclass
class Report:
    """Per-file outcomes for one run, plus the failure counts that decide the exit code."""

    outcomes: dict[str, str] = field(default_factory=dict)  # "session/file" -> outcome
    contract_failures: int = 0
    fetch_failures: int = 0

    def set(self, key: str, outcome: str) -> None:
        assert outcome in OUTCOMES, outcome
        self.outcomes[key] = outcome

    def merge(self, other: Report) -> None:
        self.outcomes.update(other.outcomes)
        self.contract_failures += other.contract_failures
        self.fetch_failures += other.fetch_failures

    def counts(self) -> Counter[str]:
        return Counter(self.outcomes.values())

    @property
    def exit_code(self) -> int:
        if self.contract_failures:
            return EXIT_CONTRACT
        return EXIT_FETCH if self.fetch_failures else 0


# --- LIS ----------------------------------------------------------------------------------------


def _changed_entries(url: str) -> list[dict[str, Any]]:
    """Every manifest line that archived a new version of `url`, oldest first."""
    target = redact(url)
    return [
        e
        for e in read_manifest()
        if e.get("url") == target and e.get("changed") and e.get("status") == 200
    ]


def _versions_to_load(src: SourceFile) -> list[dict[str, Any]]:
    """The archived versions bronze should hold: all of them (D-34.4) or the newest."""
    if keeps_all_versions(src.session_code, src.file):
        return _changed_entries(src.url)
    newest = last_entry(src.url, changed_only=True)
    return [newest] if newest else []


def _load_lis_versions(src: SourceFile, *, force: bool, rebuild: bool, report: Report) -> None:
    """Validate and load every version this file should have in bronze, skipping finished work.

    Bronze is never emptied before the new parts exist: a part is replaced only after its
    successor is written, so a version that fails its contract leaves the last good one in
    place (invariant 9).
    """
    entries = _versions_to_load(src)
    table = load_contract(src.era, src.file).table
    loaded: set[Path] = set()
    superseded = 0
    for i, entry in enumerate(entries):
        rel = entry["archive_path"]
        newest = i == len(entries) - 1
        try:
            if not validated_path(rel).exists():
                if not newest and validation_status(rel) is False:
                    # It failed, was reported while it was the newest version, and a newer
                    # version has replaced it. Re-checking it (even under --force) would only
                    # fail again and keep every later run at exit 2.
                    superseded += 1
                    continue
                validate_file(
                    era=src.era, session_code=src.session_code, file=src.file, archive_rel=rel
                )
            out = part_path(table, src.session_code, rel)
            if force or rebuild or not out.exists():
                write_lis_bronze(src.era, src.session_code, src.file, rel)
            loaded.add(out)
        except SchemaContractError as exc:
            report.contract_failures += 1
            report.set(src.key, "contract_failed")
            log.error(
                "contract_failed session_code=%s file=%s\n%s", src.session_code, src.file, exc
            )
    if superseded:
        log.info(
            "superseded_invalid_versions session_code=%s file=%s count=%d (skipped)",
            src.session_code,
            src.file,
            superseded,
        )
    if rebuild and loaded and keeps_all_versions(src.session_code, src.file):
        # Versioned partitions keep one part per valid version; drop anything else (for
        # example parts written under an older naming scheme).
        for part in partition_dir(table, src.session_code).glob("part-*.parquet"):
            if part not in loaded:
                part.unlink()


def process_lis(
    client: PoliteClient | None,
    session_code: str,
    files: list[str] | None,
    *,
    backfill: bool = False,
    force: bool = False,
    dry_run: bool = False,
    rebuild_bronze: bool = False,
) -> Report:
    """Fetch, validate and load one LIS session. Returns the per-file report."""
    report = Report()
    for src in lis_files(session_code, files):
        prev = last_entry(src.url, changed_only=True)
        skip_network = rebuild_bronze or (backfill and prev is not None and not force)
        if dry_run:
            action = "skip (already archived)" if skip_network else "GET (conditional)"
            log.info(
                "plan session_code=%s file=%s url=%s action=%s",
                session_code,
                src.file,
                src.url,
                action,
            )
            report.set(src.key, "planned")
            continue
        if rebuild_bronze:
            report.set(src.key, "rebuilt")
        elif skip_network:
            report.set(src.key, "skipped")
        else:
            try:
                assert client is not None
                result = fetch_file(client, src, force=force)
            except FetchError as exc:
                report.fetch_failures += 1
                report.set(src.key, "fetch_failed")
                log.error(
                    "fetch_failed session_code=%s file=%s error=%s", session_code, src.file, exc
                )
                continue
            if result.status == 404:
                report.set(src.key, "absent")
            else:
                report.set(src.key, "archived" if result.changed else "unchanged")
        _load_lis_versions(src, force=force, rebuild=rebuild_bronze, report=report)
    return report


# --- LegiScan -----------------------------------------------------------------------------------


def _last_legiscan_archive(code: str) -> str | None:
    rel = None
    for e in read_manifest():
        if (
            e.get("source_era") == "legiscan"
            and e.get("session_code") == code
            and e.get("archive_path")
        ):
            rel = e["archive_path"]
    return rel


def legiscan_tables_for(session_code: str) -> tuple[str, ...]:
    """Bronze tables to load from one LegiScan dataset.

    The live session and sessions registered for party only (2025, 2026) load just the people
    records: bills, actions and votes for those years come from LIS (D-05, D-25).
    """
    role = next((s.role for s in LEGISCAN_SESSIONS if s.session_code == session_code), "")
    if session_code == live_session() or role in LEGISCAN_PEOPLE_ONLY_ROLES:
        return LEGISCAN_PEOPLE_ONLY
    return LEGISCAN_TABLES


def process_legiscan(
    client: PoliteClient | None,
    codes: list[str],
    *,
    backfill: bool = False,
    force: bool = False,
    dry_run: bool = False,
    rebuild_bronze: bool = False,
) -> Report:
    """Fetch, validate and load LegiScan datasets; legiscan_tables_for picks the tables."""
    report = Report()
    keys = {c: f"{c}/legiscan" for c in codes}
    if dry_run:
        for c in codes:
            log.info("plan source=legiscan session_code=%s action=list+download if hash changed", c)
            report.set(keys[c], "planned")
        return report
    archived = {c: _last_legiscan_archive(c) for c in codes}
    to_fetch = (
        [] if rebuild_bronze else [c for c in codes if force or not backfill or archived[c] is None]
    )
    for c in codes:
        report.set(keys[c], "rebuilt" if rebuild_bronze else "skipped")
    if to_fetch:
        assert client is not None
        wanted = [s for s in LEGISCAN_SESSIONS if s.session_code in to_fetch]
        try:
            mapping = match_legiscan_sessions(get_dataset_list(client), wanted)
        except (FetchError, MissingKeyError) as exc:
            log.error("fetch_failed source=legiscan error=%s", exc)
            report.fetch_failures += len(to_fetch)
            for c in to_fetch:
                report.set(keys[c], "fetch_failed")
            return report
        except SessionMappingError as exc:
            # The dataset list no longer matches our registry: a person must look (exit 2).
            log.error("contract_failed source=legiscan\n%s", exc)
            report.contract_failures += len(to_fetch)
            for c in to_fetch:
                report.set(keys[c], "contract_failed")
            return report
        for c in to_fetch:  # one at a time, so one failed download does not block the rest
            try:
                r = fetch_dataset(client, c, mapping[c], force=force)
            except FetchError as exc:
                log.error("fetch_failed source=legiscan session_code=%s error=%s", c, exc)
                report.fetch_failures += 1
                report.set(keys[c], "fetch_failed")
                continue
            report.set(keys[c], "archived" if r.changed else "unchanged")
    for c in codes:
        if report.outcomes[keys[c]] == "fetch_failed":
            continue
        rel = _last_legiscan_archive(c)
        if rel is None:
            report.fetch_failures += 1
            report.set(keys[c], "fetch_failed")
            continue
        tables = legiscan_tables_for(c)
        try:
            if not validated_path(rel).exists():
                validate_legiscan_dataset(session_code=c, archive_rel=rel)
            # write_legiscan_bronze replaces each table's part only after the new one is written.
            if force or rebuild_bronze or not all(part_path(t, c, rel).exists() for t in tables):
                write_legiscan_bronze(c, rel, tables=tables)
        except SchemaContractError as exc:
            report.contract_failures += 1
            report.set(keys[c], "contract_failed")
            log.error("contract_failed source=legiscan session_code=%s\n%s", c, exc)
    return report


# --- One run at a time --------------------------------------------------------------------------


class LockTimeout(RuntimeError):
    pass


@contextmanager
def run_lock(timeout: float, poll: float = 5.0) -> Iterator[None]:
    """Hold an exclusive lock on the data folder for the whole run.

    The hourly job and a run started by hand must never write the manifest or the same bronze
    partition at once. An OS file lock (flock) is released automatically if the process dies,
    so a crashed run can never leave the pipeline locked.
    """
    path = settings.raw_dir() / ".ingest.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as fh:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    msg = f"another ingest run held {path} for {timeout:.0f}s"
                    raise LockTimeout(msg) from None
                log.info("waiting for lock path=%s", path)
                time.sleep(poll)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


# --- Command line -------------------------------------------------------------------------------


def _split(value: str | None) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()] if value else []


def main(
    argv: list[str] | None = None,
    *,
    client_factory: Callable[[], PoliteClient] = PoliteClient,
) -> int:
    """Run ingestion and return the exit code. Tests pass `client_factory` to stay offline."""
    ap = argparse.ArgumentParser(prog="ingest.run", description=__doc__.split("\n")[0])
    ap.add_argument("--sessions", help="comma-separated LIS session codes, e.g. 20271")
    ap.add_argument("--live", action="store_true", help="the live LIS session (config/splits)")
    ap.add_argument("--files", help="comma-separated canonical file names, e.g. Bills,History")
    ap.add_argument("--legiscan-sessions", help="comma-separated LegiScan session codes")
    ap.add_argument("--backfill", action="store_true", help="every closed session in D-05")
    ap.add_argument("--force", action="store_true", help="refetch and rebuild even if done")
    ap.add_argument("--dry-run", action="store_true", help="print the plan, download nothing")
    ap.add_argument(
        "--rebuild-bronze", action="store_true", help="no network: rewrite bronze from validated/"
    )
    ap.add_argument(
        "--lock-timeout", type=float, default=1800, help="seconds to wait for another run"
    )
    args = ap.parse_args(argv)

    run_id = uuid.uuid4().hex[:8]
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=logging.INFO,
            format=f"%(asctime)s level=%(levelname)s run_id={run_id} %(name)s %(message)s",
        )
    live = live_session()
    lis = _split(args.sessions)
    leg = _split(args.legiscan_sessions)
    if args.live and live not in lis:
        lis.append(live)
    if args.backfill and not lis and not leg:
        lis = [s for s in LIS_SESSIONS if s != live]
        leg = [s.session_code for s in LEGISCAN_SESSIONS if s.session_code != live]
    if not lis and not leg:
        ap.error("give --sessions, --live, --legiscan-sessions or --backfill")
    unknown = [s for s in lis if s not in LIS_SESSIONS]
    unknown_leg = [s for s in leg if s not in {x.session_code for x in LEGISCAN_SESSIONS}]
    if unknown or unknown_leg:
        ap.error(
            f"not in scope (D-05): LIS {unknown or '-'}, LegiScan {unknown_leg or '-'}; "
            f"LIS sessions are {sorted(LIS_SESSIONS)}"
        )
    files = _split(args.files) or None
    if files:
        try:
            for s in lis:
                lis_files(s, files)
        except KeyError as exc:
            ap.error(str(exc))
    log.info(
        "start data_root=%s lis=%s legiscan=%s files=%s dry_run=%s rebuild_bronze=%s",
        settings.data_root(),
        lis,
        leg,
        files or "all",
        args.dry_run,
        args.rebuild_bronze,
    )

    report = Report()
    opts = {
        "backfill": args.backfill,
        "force": args.force,
        "dry_run": args.dry_run,
        "rebuild_bronze": args.rebuild_bronze,
    }
    needs_network = not (args.dry_run or args.rebuild_bronze)
    try:
        with run_lock(args.lock_timeout):
            client = client_factory() if needs_network else None
            try:
                for s in lis:
                    report.merge(process_lis(client, s, files, **opts))
                if leg:
                    report.merge(process_legiscan(client, leg, **opts))
            finally:
                if client:
                    client.close()
    except LockTimeout as exc:
        log.error("lock_timeout error=%s", exc)
        return EXIT_FETCH

    for key, outcome in sorted(report.outcomes.items()):
        log.info("result file=%s outcome=%s", key, outcome)
    counts = " ".join(f"{k}={v}" for k, v in sorted(report.counts().items()))
    log.info(
        "done files=%d %s contract_failures=%d fetch_failures=%d exit=%d",
        len(report.outcomes),
        counts,
        report.contract_failures,
        report.fetch_failures,
        report.exit_code,
    )
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())
