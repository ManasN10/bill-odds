"""Shared helpers for the Phase 0 reconnaissance scripts.

These scripts are kept and rerunnable, but they are deliberately simple: the real ingestion
package arrives in Phase 1. What they share is one polite HTTP client, so every request to LIS
follows the same rules (the LIS data-file terms ask for limited download frequency and attribution):

* a descriptive User-Agent with a contact,
* at least 1 second between requests to the same host,
* conditional GETs (If-None-Match / If-Modified-Since) when re-downloading,
* timeouts and a few retries with exponential backoff.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = REPO_ROOT / "data" / "raw"
RECON_DIR = REPO_ROOT / "docs" / "recon"


def _site_contact() -> str:
    """The public contact email from config/site.yaml (D-16, D-26).

    Read from config rather than written here, so changing the contact never needs a code change.
    """
    with open(REPO_ROOT / "config" / "site.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)["site"]["contact_email"]


# BILLODDS_CONTACT still overrides the config value, for example in a test run.
CONTACT = os.environ.get("BILLODDS_CONTACT") or _site_contact()
USER_AGENT = f"BillOdds-Research/0.1 (+contact: {CONTACT})"

BLOB_BASE = "https://lis.blob.core.windows.net/lisfiles"
LEGACY_BASE = "https://legacylis.virginia.gov/SiteInformation/csv"

# New LIS (Azure blob) file names. Blob names are case-sensitive; the help page documents
# upper case (".../20251/BILLS.CSV"), so that is the canonical spelling we probe first.
NEW_FILES = [
    "Bills",
    "CommitteeMembers",
    "Committees",
    "Docket",
    "Amendments",
    "FiscalImpactStatements",
    "Members",
    "Section",
    "Sponsors",
    "SubCommitteeMembers",
    "Subdocket",
    "Summaries",
    "Vote",
    "VoteStatements",
    "History",
]

# Legacy LIS file names exactly as linked from legacylis.virginia.gov/SiteInformation/ftp.html.
# The legacy host is IIS, which matches file names case-insensitively.
LEGACY_FILES = [
    "Amendments.csv",
    "Bills.csv",
    "CiBillSubjects.csv",
    "CiParentChildSubjects.csv",
    "CommitteeMembers.csv",
    "Committees.csv",
    "Docket.csv",
    "Fiscalimpactstatements.csv",
    "History.csv",
    "Members.csv",
    "Section.csv",
    "Sponsors.csv",
    "SubCommitteeMembers.csv",
    "Subdocket.csv",
    "Summaries.csv",
    "Vote.csv",
    "VoteStatements.csv",
]


class PoliteClient:
    """An httpx client that waits at least `min_interval` seconds between requests per host.

    Thread-safe: each host has its own lock, so two threads can work on two different hosts
    at once without either host seeing more than one request per interval.
    """

    def __init__(self, min_interval: float = 1.1, timeout: float = 60.0, retries: int = 3):
        self.min_interval = min_interval
        self.retries = retries
        self._client = httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=httpx.Timeout(timeout, connect=20.0),
            follow_redirects=False,  # a redirect is a finding (e.g. lis.virginia.gov -> help page)
        )
        self._locks: dict[str, threading.Lock] = {}
        self._last: dict[str, float] = {}
        self._meta = threading.Lock()

    def _wait_turn(self, host: str) -> threading.Lock:
        with self._meta:
            lock = self._locks.setdefault(host, threading.Lock())
        lock.acquire()
        gap = time.monotonic() - self._last.get(host, 0.0)
        if gap < self.min_interval:
            time.sleep(self.min_interval - gap)
        return lock

    def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        host = urlparse(url).netloc
        delay = 2.0
        for attempt in range(self.retries + 1):
            lock = self._wait_turn(host)
            try:
                resp = self._client.request(method, url, **kwargs)
                # Server errors and throttling are retried with backoff; 404 is an answer.
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    time.sleep(delay)
                    delay *= 2
                    continue
                return resp
            except httpx.TransportError:
                if attempt == self.retries:
                    raise
                time.sleep(delay)
                delay *= 2
            finally:
                self._last[host] = time.monotonic()
                lock.release()
        raise RuntimeError("unreachable")

    def head(self, url: str) -> httpx.Response:
        return self.request("HEAD", url)

    def download(
        self, url: str, dest: Path, etag: str | None = None, last_modified: str | None = None
    ) -> tuple[int, int, dict[str, str]]:
        """Stream `url` to `dest` atomically. Returns (status, bytes_written, validators).

        `validators` holds the response's own ETag and Last-Modified, which the caller stores
        for the next conditional GET (not the values from an earlier HEAD, which may be stale).

        Sends a conditional GET when an ETag or Last-Modified from a previous download is
        known; a 304 means the local copy is current and nothing is written.
        """
        headers = {}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        host = urlparse(url).netloc
        lock = self._wait_turn(host)
        try:
            with self._client.stream("GET", url, headers=headers) as resp:
                validators = {
                    "etag": resp.headers.get("etag", ""),
                    "last_modified": resp.headers.get("last-modified", ""),
                }
                if resp.status_code != 200:
                    return resp.status_code, 0, validators
                dest.parent.mkdir(parents=True, exist_ok=True)
                tmp = dest.with_suffix(dest.suffix + ".part")
                n = 0
                with tmp.open("wb") as fh:
                    for chunk in resp.iter_bytes(1 << 20):
                        fh.write(chunk)
                        n += len(chunk)
                tmp.replace(dest)  # atomic rename: no half-written files
                return 200, n, validators
        finally:
            self._last[host] = time.monotonic()
            lock.release()

    def close(self) -> None:
        self._client.close()
