"""After a deploy: is the live site serving this run's files? (D-60)

    python -m pipeline.deploy check-live --tree web/public/data [--url https://...]

Vercel can report success and still serve the previous deployment for a moment, or a
misconfigured domain can point elsewhere. The pipeline counts a deploy as done only once the
public site's `status.json` and `meta.json` are the ones this run built (same generation time
and model version). The request carries a cache-busting query, and `/data/*` is cached for a
minute at most (web/vercel.json). It retries for about three minutes, then fails the run: no
deploy marker is written, so the next run deploys again.
"""

from __future__ import annotations

import argparse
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
    if get is None:
        import httpx

        def get(u):
            return httpx.get(u, timeout=20, headers={"User-Agent": "bill-odds-pipeline"},
                             follow_redirects=True)  # fmt: skip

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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline.deploy", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-live")
    c.add_argument("--tree", type=Path, required=True)
    c.add_argument("--url", default=None, help="default: config/site.yaml site.url")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    url = (
        args.url or yaml.safe_load((REPO_ROOT / "config" / "site.yaml").read_text())["site"]["url"]
    )
    try:
        check_live(url, args.tree, tag=os.environ.get("GITHUB_RUN_ID", "local") + "-")
    except NotLive as exc:
        log.error("event=not_live error=%s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
