"""One GitHub issue per problem type, updated in place, closed when it clears (owner, D-60).

    python -m pipeline.issues sync --findings RUN/findings.json [--dry-run]
    python -m pipeline.issues failure --run-url URL [--failed true|false] [--dry-run]

Each finding has a type (`lis-freshness`, `forecast-held`, `sanity`, `unmapped-actions`,
`overdue-records`, `pipeline-failure`). Its issue carries the label `pipeline:<type>`, which is
how the next run finds it:
- active, no open issue: open one;
- active, open issue: replace its body (no comment per hour, so the issue stays readable);
- clear, open issue: comment that it cleared, with the run's link, and close it.

`--dry-run` (rehearsals) logs what it would do and calls nothing. The token is the workflow's
own GITHUB_TOKEN with `issues: write`, given only to the job that runs this.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

log = logging.getLogger("pipeline.issues")
API = "https://api.github.com"
LABEL = "pipeline"


class GitHub:
    """The four REST calls the sync needs, with the workflow's token."""

    def __init__(self, repo: str, token: str):
        import httpx

        self.repo = repo
        self.http = httpx.Client(
            base_url=API,
            timeout=20,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "bill-odds-pipeline",
            },
        )

    def _ok(self, r):
        r.raise_for_status()
        return r.json()

    def open_issues(self, label: str) -> list[dict]:
        return self._ok(
            self.http.get(f"/repos/{self.repo}/issues", params={"state": "open", "labels": label})
        )

    def ensure_label(self, name: str) -> None:
        """Create a missing label first: an issue created with an unknown label may lose it, and
        then the next run would not find the issue and open another one every hour."""
        r = self.http.get(f"/repos/{self.repo}/labels/{name}")
        if r.status_code == 404:
            self._ok(
                self.http.post(f"/repos/{self.repo}/labels", json={"name": name, "color": "6b7280"})
            )
        else:
            r.raise_for_status()

    def create(self, title: str, body: str, labels: list[str]) -> dict:
        return self._ok(
            self.http.post(
                f"/repos/{self.repo}/issues", json={"title": title, "body": body, "labels": labels}
            )
        )

    def edit(self, number: int, **fields) -> dict:
        return self._ok(self.http.patch(f"/repos/{self.repo}/issues/{number}", json=fields))

    def comment(self, number: int, body: str) -> dict:
        return self._ok(
            self.http.post(f"/repos/{self.repo}/issues/{number}/comments", json={"body": body})
        )


class DryRun:
    """Logs instead of calling GitHub (rehearsals)."""

    def __init__(self):
        self.actions: list[tuple] = []

    def open_issues(self, label):
        return []

    def ensure_label(self, name):
        pass

    def create(self, title, body, labels):
        self.actions.append(("create", title))
        log.info("event=dry_run action=create title=%r labels=%s", title, labels)
        return {"number": 0}

    def edit(self, number, **fields):
        self.actions.append(("edit", number))
        return {}

    def comment(self, number, body):
        self.actions.append(("comment", number))
        return {}


def footer(run_url: str | None) -> str:
    return f"\n\n---\nUpdated by the pipeline run {run_url}." if run_url else ""


def sync(client, findings: dict[str, dict], run_url: str | None = None) -> list[tuple]:
    """Bring each type's issue in line with its finding; returns what was done."""
    done = []
    for kind, f in sorted(findings.items()):
        if kind.startswith("_"):
            continue
        label = f"{LABEL}:{kind}"
        existing = client.open_issues(label)
        body = f["body"] + footer(run_url)
        if f["active"] and not existing:
            for name in (LABEL, label):
                client.ensure_label(name)
            n = client.create(f["title"], body, [LABEL, label])["number"]
            done.append(("opened", kind, n))
        elif f["active"]:
            for issue in existing[:1]:
                client.edit(issue["number"], body=body)
                done.append(("updated", kind, issue["number"]))
        else:
            for issue in existing:
                client.comment(issue["number"], f"Cleared.{footer(run_url)}")
                client.edit(issue["number"], state="closed", state_reason="completed")
                done.append(("closed", kind, issue["number"]))
    for action, kind, n in done:
        log.info("event=issue action=%s type=%s number=%s", action, kind, n)
    return done


def failure_finding(failed: bool, run_url: str | None, detail: str = "") -> dict:
    return {
        "pipeline-failure": {
            "type": "pipeline-failure",
            "active": failed,
            "title": "The pipeline run failed",
            "body": "A run of the live pipeline failed, so nothing new was published; the site "
            "keeps the last good forecasts and shows its stale notice once they are old "
            f"(invariant 9).\n\nJobs: {detail or 'n/a'}\n\nThe failing step and its log: {run_url}",
            "details": {"jobs": detail},
        }
    }


def client_for(dry_run: bool):
    if dry_run:
        return DryRun()
    return GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])


def main(argv: list[str] | None = None, *, client=None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline.issues", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sync")
    s.add_argument("--findings", type=Path, required=True)
    f = sub.add_parser("failure")
    f.add_argument("--failed", choices=("true", "false"), required=True)
    f.add_argument("--detail", default="", help="each job's result")
    for p in (s, f):
        p.add_argument("--run-url", default=None)
        p.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    client = client or client_for(args.dry_run)
    if args.cmd == "sync":
        sync(client, json.loads(args.findings.read_text()), args.run_url)
    else:
        finding = failure_finding(args.failed == "true", args.run_url, args.detail)
        sync(client, finding, args.run_url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
