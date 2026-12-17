"""Command line for ingestion: fetch, validate, write bronze (section 1.6, backfill parts).

Usage:
    uv run python -m ingest.run --backfill [--dry-run]            # every closed session in D-05
    uv run python -m ingest.run --sessions 20271 [--files Bills,History] [--force]
    uv run python -m ingest.run --legiscan-sessions 20271          # 2027 people records only

Backfill. Closed sessions no longer change, so the backfill downloads each historical file once:
a file that already has an archived version is not requested again (pass --force to refetch).
It can be stopped and rerun at any point; each step checks what is already done (archived,
validated, in bronze) and continues from there.

Exit codes: 0 success or unchanged, 2 contract violation, 3 fetch failure. When both kinds of
failure happen in one run, 2 wins: a broken contract needs a person, a fetch failure may not.
"""

from __future__ import annotations

import argparse
import logging
import sys
import uuid
from pathlib import Path

from ingest import settings
from ingest.fetch import FetchError, PoliteClient, fetch_file, last_entry
from ingest.legiscan import MissingKeyError, fetch_sessions
from ingest.sources import LEGISCAN_SESSIONS, LIS_SESSIONS, lis_files, live_session
from ingest.to_parquet import (
    LEGISCAN_PEOPLE_ONLY,
    LEGISCAN_TABLES,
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
)

EXIT_FETCH = 3
log = logging.getLogger("ingest.run")


def _bronze_done(table: str, session_code: str, sha256: str) -> bool:
    return (partition_dir(table, session_code) / f"part-{sha256[:12]}.parquet").exists()


def process_lis(
    client: PoliteClient | None,
    session_code: str,
    files: list[str] | None,
    *,
    backfill: bool,
    force: bool,
    dry_run: bool,
) -> tuple[int, int]:
    """Fetch, validate and load one LIS session. Returns (contract failures, fetch failures)."""
    contract_fail = fetch_fail = 0
    for src in lis_files(session_code, files):
        prev = last_entry(src.url, changed_only=True)
        skip_network = backfill and prev is not None and not force
        if dry_run:
            action = "skip (already archived)" if skip_network else "GET (conditional)"
            log.info(
                "plan session_code=%s file=%s url=%s action=%s",
                session_code,
                src.file,
                src.url,
                action,
            )
            continue
        try:
            if not skip_network:
                assert client is not None
                fetch_file(client, src, force=force)
        except FetchError as exc:
            fetch_fail += 1
            log.error("fetch_failed session_code=%s file=%s error=%s", session_code, src.file, exc)
            continue
        entry = last_entry(src.url, changed_only=True)
        if entry is None:  # an optional file that LIS has not published yet
            continue
        rel = entry["archive_path"]
        try:
            if not validated_path(rel).exists():
                validate_file(
                    era=src.era, session_code=session_code, file=src.file, archive_rel=rel
                )
            table = load_contract(src.era, src.file).table
            if force or not _bronze_done(table, session_code, entry["sha256"]):
                write_lis_bronze(src.era, session_code, src.file, rel)
        except SchemaContractError as exc:
            contract_fail += 1
            log.error("contract_failed session_code=%s file=%s\n%s", session_code, src.file, exc)
    return contract_fail, fetch_fail


def process_legiscan(
    client: PoliteClient | None, codes: list[str], *, backfill: bool, force: bool, dry_run: bool
) -> tuple[int, int]:
    contract_fail = fetch_fail = 0
    if dry_run:
        for c in codes:
            log.info("plan source=legiscan session_code=%s action=list+download if hash changed", c)
        return 0, 0
    archived = {c: _last_legiscan_archive(c) for c in codes}
    to_fetch = [c for c in codes if force or not backfill or archived[c] is None]
    if to_fetch:
        try:
            assert client is not None
            fetch_sessions(client, to_fetch, force=force)
        except (FetchError, MissingKeyError) as exc:
            log.error("fetch_failed source=legiscan error=%s", exc)
            return 0, len(to_fetch)
    for c in codes:
        rel = _last_legiscan_archive(c)
        if rel is None:
            fetch_fail += 1
            continue
        tables = LEGISCAN_PEOPLE_ONLY if c == live_session() else LEGISCAN_TABLES
        try:
            if not validated_path(rel).exists():
                validate_legiscan_dataset(session_code=c, archive_rel=rel)
            sha = Path(rel).stem.split("__")[1]
            if force or not all(_bronze_done(t, c, sha) for t in tables):
                write_legiscan_bronze(c, rel, tables=tables)
        except SchemaContractError as exc:
            contract_fail += 1
            log.error("contract_failed source=legiscan session_code=%s\n%s", c, exc)
    return contract_fail, fetch_fail


def _last_legiscan_archive(code: str) -> str | None:
    from ingest.fetch import read_manifest

    rel = None
    for e in read_manifest():
        if (
            e.get("source_era") == "legiscan"
            and e.get("session_code") == code
            and e.get("archive_path")
        ):
            rel = e["archive_path"]
    return rel


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ingest.run", description=__doc__.split("\n")[0])
    ap.add_argument("--sessions", help="comma-separated LIS session codes, e.g. 20271")
    ap.add_argument("--files", help="comma-separated canonical file names, e.g. Bills,History")
    ap.add_argument("--legiscan-sessions", help="comma-separated LegiScan session codes")
    ap.add_argument("--backfill", action="store_true", help="every closed session in D-05")
    ap.add_argument("--force", action="store_true", help="refetch and rebuild even if done")
    ap.add_argument("--dry-run", action="store_true", help="print the plan, download nothing")
    args = ap.parse_args(argv)

    run_id = uuid.uuid4().hex[:8]
    logging.basicConfig(
        level=logging.INFO,
        format=f"%(asctime)s level=%(levelname)s run_id={run_id} %(name)s %(message)s",
    )
    live = live_session()
    lis = args.sessions.split(",") if args.sessions else []
    leg = args.legiscan_sessions.split(",") if args.legiscan_sessions else []
    if args.backfill and not lis and not leg:
        lis = [s for s in LIS_SESSIONS if s != live]
        leg = [s.session_code for s in LEGISCAN_SESSIONS if s.session_code != live]
    if not lis and not leg:
        ap.error("give --sessions, --legiscan-sessions or --backfill")
    files = args.files.split(",") if args.files else None
    log.info(
        "start data_root=%s lis=%s legiscan=%s dry_run=%s",
        settings.data_root(),
        lis,
        leg,
        args.dry_run,
    )

    contract_fail = fetch_fail = 0
    client = None if args.dry_run else PoliteClient()
    try:
        for s in lis:
            c, f = process_lis(
                client, s, files, backfill=args.backfill, force=args.force, dry_run=args.dry_run
            )
            contract_fail += c
            fetch_fail += f
        if leg:
            c, f = process_legiscan(
                client, leg, backfill=args.backfill, force=args.force, dry_run=args.dry_run
            )
            contract_fail += c
            fetch_fail += f
    finally:
        if client:
            client.close()
    code = EXIT_CONTRACT if contract_fail else EXIT_FETCH if fetch_fail else 0
    log.info("done contract_failures=%d fetch_failures=%d exit=%d", contract_fail, fetch_fail, code)
    return code


if __name__ == "__main__":
    sys.exit(main())
