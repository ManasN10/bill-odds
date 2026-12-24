"""The dead-man's switch (Phase 5.4, D-60): Healthchecks.io hears from every finished run.

    python -m pipeline.healthcheck success|fail [--message TEXT]

A run that ends well pings the check, early exits included (a skipped tick, a gate that found
nothing new): the check's period and grace are set on Healthchecks.io to match the schedule,
so a pipeline that stops running at all, which no GitHub issue could report, sends an alert
there. A failed run pings `/fail`, which alerts at once.

The URL comes from the secret HEALTHCHECKS_PING_URL. Without it, nothing is sent (a rehearsal
gets no secret, so it never resets the live check's timer). A ping never fails the run: it is
tried three times with a short timeout and any error is logged.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time

log = logging.getLogger("pipeline.healthcheck")


def ping(url: str | None, kind: str, message: str = "", *, post=None, sleep=time.sleep) -> bool:
    if not url:
        log.info("event=healthcheck_skipped reason=no_url kind=%s", kind)
        return False
    target = url.rstrip("/") + ("/fail" if kind == "fail" else "")
    if post is None:
        import httpx

        def post(u, content):
            return httpx.post(
                u, content=content, timeout=10, headers={"User-Agent": "bill-odds-pipeline"}
            )

    for attempt in range(3):
        try:
            r = post(target, message.encode()[:10_000])
            if r.status_code < 300:
                log.info("event=healthcheck_sent kind=%s", kind)
                return True
            log.warning("event=healthcheck_status status=%s attempt=%d", r.status_code, attempt)
        except Exception as exc:  # never fail the run over a ping
            log.warning("event=healthcheck_error error=%s attempt=%d", exc, attempt)
        sleep(2**attempt)
    return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline.healthcheck", description=__doc__.splitlines()[0])
    ap.add_argument("kind", choices=("success", "fail"))
    ap.add_argument("--message", default="")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    ping(os.environ.get("HEALTHCHECKS_PING_URL"), args.kind, args.message)
    return 0  # always: a ping is never the reason a run fails


if __name__ == "__main__":
    sys.exit(main())
