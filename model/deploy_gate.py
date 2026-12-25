"""Deploy only when something that shapes the site has changed (D-52).

    uv run python -m model.deploy_gate check [--force]    # deploy=true|false
    uv run python -m model.deploy_gate mark --url URL      # after a successful deploy

What decides the site's content. Three things, and nothing else:
1. **the code and config**, i.e. the git commit;
2. **the data**: the set of archived LIS and LegiScan versions (each manifest line that archived a
   new version, named by its fetch time and hash). The warehouse is rebuilt from exactly these
   files, and a rebuild from the same files gives the same forecasts: `data_through_date` comes
   from the events, never from the clock (D-37.4);
3. **the Eastern calendar date**, because `model.publish` lists only hearings on or after today.

The fingerprint is the SHA-256 of those three. A run whose fingerprint was already deployed stops
before building anything, so a second run with unchanged LIS data exits early, and a new day
(or a new commit) always deploys. On the daily schedule every run is a new day, so the site's
"Updated" time and the stale notice stay honest; Phase 5 revisits this for hourly runs.

The record of what is live is a marker object, `_deploys/<fingerprint>.json`, written to the
private bucket after a deploy succeeds (write-once, like the archive). A deploy that fails leaves
no marker, so the next run tries again. `--force` deploys anyway, e.g. after a Vercel incident.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

from ingest import settings
from ingest.archive_sync import (
    EXIT_NOT_CONFIGURED,
    NotConfiguredError,
    R2Store,
    Store,
    archived_files,
    manifest_lines,
)
from model.publish import eastern_date

DEPLOY_PREFIX = "_deploys/"
# The URL `vercel deploy` prints, e.g. https://bill-odds-abc123-team.vercel.app. It reaches the
# record job from the deploy job, which runs third-party code (D-71), so it must look like one
# plain https origin before it is written into the bucket.
URL_RE = re.compile(r"https://[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+/?")
log = logging.getLogger("model.deploy_gate")


def fingerprint(
    commit: str, archive: dict[str, str], day: dt.date, heartbeat: int | None = None
) -> str:
    """SHA-256 over the commit, the archived versions (path and hash) and the Eastern date,
    plus, on session days, the heartbeat bucket (the Eastern hour // N): the hourly pipeline
    then redeploys at least every N hours, so "Updated" stays honest (D-60)."""
    payload = {
        "commit": commit,
        "archive": sorted(f"{path} {sha}" for path, sha in archive.items()),
        "eastern_date": day.isoformat(),
    }
    if heartbeat is not None:
        payload["heartbeat"] = heartbeat
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def current_commit() -> str:
    """GITHUB_SHA in Actions; otherwise the checkout's HEAD."""
    if os.environ.get("GITHUB_SHA"):
        return os.environ["GITHUB_SHA"]
    out = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
        cwd=Path(__file__).resolve().parents[1],
    )
    return out.stdout.strip()


def current_fingerprint(now: dt.datetime | None = None, bucket_hours: int | None = None) -> str:
    now = now or dt.datetime.now(dt.UTC)
    path = settings.manifest_path()
    lines = manifest_lines(path.read_text(encoding="utf-8")) if path.exists() else set()
    beat = None
    if bucket_hours:
        from model.asof import EASTERN

        beat = now.astimezone(EASTERN).hour // bucket_hours
    return fingerprint(current_commit(), archived_files(lines), eastern_date(now), beat)


def marker_key(fp: str) -> str:
    return f"{DEPLOY_PREFIX}{fp}.json"


def already_deployed(store: Store, fp: str) -> bool:
    return marker_key(fp) in store.list_keys()


def write_outputs(values: dict[str, str]) -> None:
    """Step outputs for later workflow steps (GITHUB_OUTPUT), when running in Actions."""
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.writelines(f"{k}={v}\n" for k, v in values.items())


def main(argv: list[str] | None = None, *, store: Store | None = None) -> int:
    ap = argparse.ArgumentParser(prog="model.deploy_gate", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="should this run deploy?")
    check.add_argument("--force", action="store_true", help="deploy even if already deployed")
    check.add_argument(
        "--session-day",
        action="store_true",
        help="redeploy every publish.heartbeat_hours_in_session hours",
    )
    mark = sub.add_parser("mark", help="record a successful deploy")
    mark.add_argument("--url", required=True, help="the deployment URL Vercel printed")
    mark.add_argument("--fingerprint", help="the value check printed (default: recompute)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    try:
        store = store or R2Store()
    except NotConfiguredError as exc:
        log.error("event=not_configured error=%s", exc)
        return EXIT_NOT_CONFIGURED

    if args.command == "check":
        hours = None
        if args.session_day:
            import yaml

            site = yaml.safe_load(
                (Path(__file__).resolve().parents[1] / "config" / "site.yaml").read_text()
            )
            hours = site["publish"]["heartbeat_hours_in_session"]
        fp = current_fingerprint(bucket_hours=hours)
        seen = already_deployed(store, fp)
        deploy = args.force or not seen
        reason = "forced" if args.force else "already_deployed" if seen else "inputs_changed"
        log.info("event=gate deploy=%s reason=%s fingerprint=%s", str(deploy).lower(), reason, fp)
        write_outputs({"deploy": str(deploy).lower(), "fingerprint": fp, "reason": reason})
        return 0

    if not URL_RE.fullmatch(args.url):
        log.error("event=bad_url url=%r", args.url[:200])
        return 1
    fp = args.fingerprint or current_fingerprint()
    record = {
        "fingerprint": fp,
        "commit": current_commit(),
        "deployed_at_utc": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "url": args.url,
        "run_id": os.environ.get("GITHUB_RUN_ID"),
    }
    written = store.put_new(marker_key(fp), (json.dumps(record, sort_keys=True) + "\n").encode())
    log.info("event=marked fingerprint=%s new=%s url=%s", fp, str(written).lower(), args.url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
