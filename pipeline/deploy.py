"""Before a deploy: is this run still the newest? After it: is the live site serving it? (D-60)

    python -m pipeline.deploy check-newest --tree web/public/data --audit-dir AUDIT [--url ...]
    python -m pipeline.deploy check-live --tree web/public/data [--url https://...]

**Never older (check-newest, D-71).** GitHub can re-run any job of an old run for as long as its
artifact lasts (7 days). Re-running an old deploy job would put that run's forecasts back on the
site over newer ones. So before it deploys, the deploy job compares this run's generation time
with two others, and refuses if either is newer:
- the head manifest of the audit log, the newest forecast already on the record, which may not
  be on the site yet if its own deploy failed. This check alone already keeps older forecasts
  off the site: a newer run with different forecasts always writes a newer snapshot, and one
  with the same forecasts writes none, so what an old run would restore is the same numbers;
- the live site's `status.json`, which is what readers see now. It also catches that last case,
  where the numbers are the same but the "Updated" time and the stale notice would go back. A
  404 means nothing is live yet. If the site cannot be read after a few tries (an outage, or a
  broken deploy), the check warns and relies on the audit log alone, so a deploy can still
  repair a broken site.
An equal time is the same run, so re-running a deploy that failed is still allowed.

Vercel can report success and still serve the previous deployment for a moment, or a
misconfigured domain can point elsewhere. The pipeline counts a deploy as done only once the
public site's `status.json` and `meta.json` are the ones this run built (same generation time
and model version). The request carries a cache-busting query, and `/data/*` is cached for a
minute at most (web/vercel.json). It retries for about three minutes, then fails the run: no
deploy marker is written, so the next run deploys again.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
import time
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
log = logging.getLogger("pipeline.deploy")


class NotLive(RuntimeError):
    pass


def expected(tree: Path) -> dict:
    status = json.loads((tree / "status.json").read_text())
    meta = json.loads((tree / "meta.json").read_text())
    return {"generated_at_utc": status["generated_at_utc"], "model_version": meta["model_version"]}


def check_live(url: str, tree: Path, *, get=None, tries: int = 12, wait: float = 15,
               sleep=time.sleep, tag: str = "") -> dict:  # fmt: skip
    want = expected(tree)
    get = get or _http_get
    seen = None
    for attempt in range(tries):
        try:
            s = get(f"{url.rstrip('/')}/data/status.json?v={tag}{attempt}")
            m = get(f"{url.rstrip('/')}/data/meta.json?v={tag}{attempt}")
            if s.status_code == 200 and m.status_code == 200:
                seen = {"generated_at_utc": s.json()["generated_at_utc"],
                        "model_version": m.json()["model_version"]}  # fmt: skip
                if seen == want:
                    log.info("event=live url=%s attempt=%d", url, attempt)
                    return seen
        except Exception as exc:  # a network blip is retried like a stale answer
            log.warning("event=live_check_error error=%s attempt=%d", exc, attempt)
        sleep(wait)
    raise NotLive(f"{url} still serves {seen}, not this run's {want}")


class NotNewest(RuntimeError):
    """Something newer than this run is already live or on the record."""


def parse_utc(stamp: str) -> dt.datetime:
    """`2027-01-20T17:20:00Z` (the contract's format) as an aware UTC datetime."""
    return dt.datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(dt.UTC)


def _http_get(u):
    import httpx

    return httpx.get(u, timeout=20, headers={"User-Agent": "bill-odds-pipeline"},
                     follow_redirects=True)  # fmt: skip


class Unreadable(RuntimeError):
    """The live site gave no usable answer."""


def live_generated(url: str, *, get=None, tries: int = 4, wait: float = 15, sleep=time.sleep,
                   tag: str = "") -> dt.datetime | None:  # fmt: skip
    """When the forecasts the live site serves were generated; None if it serves none (404).
    Anything else (an error page, a timeout, a body without the field) is retried, then raises
    Unreadable."""
    get = get or _http_get
    problem = "no answer"
    for attempt in range(tries):
        try:
            r = get(f"{url.rstrip('/')}/data/status.json?v={tag}n{attempt}")
            if r.status_code == 404:
                return None
            if r.status_code == 200:
                return parse_utc(r.json()["generated_at_utc"])
            problem = f"HTTP {r.status_code}"
        except Exception as exc:  # a network blip is retried
            problem = f"{type(exc).__name__}: {exc}"
        log.warning("event=live_read_error problem=%r attempt=%d", problem, attempt)
        sleep(wait)
    raise Unreadable(f"cannot read what {url} serves ({problem})")


def check_newest(tree: Path, audit_dir: Path, url: str, **live_kw) -> dict:
    """Raise NotNewest if the live site or the audit log holds forecasts newer than this run's
    tree; otherwise return the times compared (`live` is None when nothing is live or the site
    could not be read, and `live_read` says which)."""
    from pipeline import audit

    ours = parse_utc(json.loads((tree / "status.json").read_text())["generated_at_utc"])
    try:
        live, live_read = live_generated(url, **live_kw), True
    except Unreadable as exc:
        log.warning("event=live_unreadable error=%s fallback=audit_log_only", exc)
        live, live_read = None, False
    head = audit.head(audit_dir)
    recorded = parse_utc(head[1]["generated_at_utc"]) if head else None
    problems = []
    if live is not None and live > ours:
        problems.append(f"{url} already serves forecasts generated at {live:%Y-%m-%dT%H:%M:%SZ}")
    if recorded is not None and recorded > ours:
        problems.append(f"the audit log already holds forecasts generated at "
                        f"{recorded:%Y-%m-%dT%H:%M:%SZ} ({head[0].name})")  # fmt: skip
    if problems:
        raise NotNewest(f"this run's forecasts ({ours:%Y-%m-%dT%H:%M:%SZ}) are older: "
                        + "; ".join(problems)
                        + ". An old run's deploy never goes out again; the next run deploys "
                        "the newest forecasts.")  # fmt: skip
    seen = {"ours": ours, "live": live, "recorded": recorded}
    log.info("event=newest live_read=%s %s", str(live_read).lower(),
             " ".join(f"{k}={v and v.isoformat()}" for k, v in seen.items()))  # fmt: skip
    return seen | {"live_read": live_read}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline.deploy", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-live", help="after a deploy: the live site serves this run")
    c.add_argument("--tree", type=Path, required=True)
    c.add_argument("--url", default=None, help="default: config/site.yaml site.url")
    n = sub.add_parser("check-newest", help="before a deploy: nothing newer is live or recorded")
    n.add_argument("--tree", type=Path, required=True)
    n.add_argument("--audit-dir", type=Path, required=True, help="a checkout of audit-log")
    n.add_argument("--url", default=None, help="default: config/site.yaml site.url")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    url = (
        args.url or yaml.safe_load((REPO_ROOT / "config" / "site.yaml").read_text())["site"]["url"]
    )
    tag = os.environ.get("GITHUB_RUN_ID", "local") + "-"
    try:
        if args.cmd == "check-newest":
            check_newest(args.tree, args.audit_dir, url, tag=tag)
        else:
            check_live(url, args.tree, tag=tag)
    except NotNewest as exc:
        log.error("event=not_newest error=%s", exc)
        return 1
    except NotLive as exc:
        log.error("event=not_live error=%s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
