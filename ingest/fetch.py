"""Polite, idempotent downloads with a write-once archive (Phase 1, section 1.2).

Conditional GETs
----------------
Every response from LIS carries validators: an `ETag` (a fingerprint the server computes for the
file) and `Last-Modified`. On the next fetch we send them back as `If-None-Match` and
`If-Modified-Since`. If the file has not changed, the server answers `304 Not Modified` with no
body, which costs LIS almost nothing. That is what lets us check every file hourly while staying
within the LIS request to "limit download frequency".

Some servers change the ETag without changing the bytes (for example after a re-upload). So a
`200` is not trusted to mean "changed" either: we hash the body with SHA-256 and compare it with
the last archived version. Same hash, no new archive file.

Why we archive every version
----------------------------
LIS files describe the *current* state of each bill: Bills.csv overwrites yesterday's
"Last action" with today's. Unless we keep every distinct version we fetch, that past state is
gone, and a model trained on "what was known on day d" needs exactly that past state. In 2027 it
matters even more: History.csv has not been regenerated since July 2026 (D-23), so hourly copies
of Bills, Vote and the dockets are the only record of what happened when. The archive is
write-once: file names carry the fetch time and the content hash, and nothing is overwritten.

Every fetch, changed or not, appends one line to `data/raw/_manifest.jsonl`. The manifest is the
memory between runs: the next fetch reads its validators and last hash from it.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import re
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from ingest import settings
from ingest.sources import Era, SourceFile

log = logging.getLogger(__name__)


class FetchError(RuntimeError):
    """A download that must not be archived: an error page, an empty or truncated body, a 5xx."""


# --- HTTP client --------------------------------------------------------------------------------


class PoliteClient:
    """One shared httpx client that is polite to every host it talks to.

    * waits at least `min_interval` seconds between requests to the same host;
    * retries 5xx responses, 429 and network timeouts with exponential backoff (2 s, 4 s, 8 s);
    * never retries a 4xx: a 404 or 403 is an answer, and asking again would not change it;
    * sends the project User-Agent from config/site.yaml.

    `transport` and `sleep` exist so tests can run it offline and without waiting.
    """

    RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})

    def __init__(
        self,
        *,
        min_interval: float = 1.0,
        timeout: float = 60.0,
        retries: int = 3,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.min_interval = min_interval
        self.retries = retries
        self._sleep = sleep
        self._clock = clock
        self._last_request: dict[str, float] = {}
        self._client = httpx.Client(
            headers={"User-Agent": settings.user_agent()},
            timeout=httpx.Timeout(timeout, connect=20.0),
            follow_redirects=False,  # a redirect to a help page is a finding, not a file
            transport=transport,
        )

    def _wait_turn(self, host: str) -> None:
        last = self._last_request.get(host)
        if last is not None:
            gap = self._clock() - last
            if gap < self.min_interval:
                self._sleep(self.min_interval - gap)

    def get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
        """GET `url` and read the whole body. Raises FetchError once the retries are used up.

        `redact` (see below) is applied to every URL that reaches a message, because LegiScan
        puts its API key in the query string.
        """
        host = urlparse(url).netloc
        delay = 2.0
        for attempt in range(self.retries + 1):
            self._wait_turn(host)
            try:
                resp = self._client.get(url, headers=headers or {})
                resp.read()
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                self._last_request[host] = self._clock()
                if attempt == self.retries:
                    raise FetchError(
                        f"{redact(url)}: {type(exc).__name__} after {attempt + 1} tries"
                    ) from None
                log.warning(
                    "retry url=%s reason=%s wait=%.0f", redact(url), type(exc).__name__, delay
                )
                self._sleep(delay)
                delay *= 2
                continue
            self._last_request[host] = self._clock()
            if resp.status_code in self.RETRY_STATUSES and attempt < self.retries:
                log.warning(
                    "retry url=%s status=%s wait=%.0f", redact(url), resp.status_code, delay
                )
                self._sleep(delay)
                delay *= 2
                continue
            return resp
        raise AssertionError("unreachable")

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> PoliteClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


_SECRET_PARAMS = re.compile(r"(?i)([?&](?:key|access_key)=)[^&#\s]+")


def redact(text: str) -> str:
    """Hide API keys in a URL or message: `?key=abc` becomes `?key=REDACTED`.

    LegiScan takes its key (and a per-dataset access key) in the query string, so any URL can
    carry a secret. Every URL is passed through this before it reaches a log line, the manifest
    or an exception. As a second line of defence the actual key value is also replaced, in case
    it ever appears outside a query parameter.
    """
    out = _SECRET_PARAMS.sub(r"\1REDACTED", text)
    key = os.environ.get("LEGISCAN_API_KEY")
    if key and len(key) >= 8:
        out = out.replace(key, "REDACTED")
    return out


class _RedactingFilter(logging.Filter):
    """Redact every record that httpx and httpcore log.

    httpx logs each request at INFO as `HTTP Request: GET <full url> ...`, query string included.
    Our own messages already pass URLs through `redact`; this filter covers the library's.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = ()
        return True


for _name in ("httpx", "httpcore"):
    if not any(isinstance(f, _RedactingFilter) for f in logging.getLogger(_name).filters):
        logging.getLogger(_name).addFilter(_RedactingFilter())


# --- Manifest -----------------------------------------------------------------------------------


def read_manifest(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or settings.manifest_path()
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def last_entry(url: str, *, changed_only: bool = False, path: Path | None = None) -> dict | None:
    """The most recent manifest line for a URL (optionally, the last one that archived a file)."""
    best = None
    for entry in read_manifest(path):
        if entry.get("url") != redact(url):
            continue
        if changed_only and not entry.get("changed"):
            continue
        if entry.get("status") not in (200, 304):
            continue
        best = entry
    return best


def append_manifest(entry: dict[str, Any], path: Path | None = None) -> None:
    """Append one JSON line (an append of a few hundred bytes is effectively atomic locally)."""
    path = path or settings.manifest_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {**entry, "url": redact(entry["url"])}
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


# --- Archive ------------------------------------------------------------------------------------


def write_once(path: Path, data: bytes) -> bool:
    """Write `data` to `path` atomically, never replacing an existing file.

    Writes to a temporary file in the same folder, then renames it into place, so a crash never
    leaves a half-written archive file. Returns False (and writes nothing) if `path` exists: a
    file with the same fetch time and hash prefix already holds these bytes.
    """
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        # os.link fails if the target exists, which makes "never overwrite" race-free.
        os.link(tmp, path)
    finally:
        os.unlink(tmp)
    return True


def archive_path(source: SourceFile, fetched_at: datetime, sha256: str) -> Path:
    stamp = fetched_at.strftime("%Y%m%dT%H%M%SZ")
    return (
        settings.raw_dir()
        / "lis"
        / source.session_code
        / source.file
        / f"{stamp}__{sha256[:12]}.csv"
    )


def utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


# --- Body checks and decoding -------------------------------------------------------------------

_HTML_START = re.compile(rb"^\s*(<!doctype html|<html|<\?xml|<head|<body)", re.IGNORECASE)


def check_csv_body(resp: httpx.Response, url: str) -> bytes:
    """Reject anything that is not a complete CSV body. Returns the body bytes.

    * HTML error pages served with status 200 (IIS and Azure both do this for some errors);
    * empty bodies;
    * truncated downloads: fewer bytes on the wire than the server's Content-Length.
    """
    body = resp.content
    declared = resp.headers.get("content-length")
    if declared is not None and declared.isdigit():
        # Content-Length counts bytes on the wire. Without compression that is the body itself;
        # with gzip it is the compressed size, which num_bytes_downloaded counts.
        encoded = resp.headers.get("content-encoding", "identity").lower() != "identity"
        received = resp.num_bytes_downloaded if encoded else len(body)
        if received != int(declared):
            raise FetchError(f"{redact(url)}: truncated, {received} of {declared} bytes")
    if not body.strip():
        raise FetchError(f"{redact(url)}: empty body")
    ctype = resp.headers.get("content-type", "").lower()
    if "html" in ctype or _HTML_START.match(body[:512]):
        raise FetchError(f"{redact(url)}: got an HTML page, not a CSV (content-type {ctype!r})")
    return body


def decode(raw: bytes) -> tuple[str, str]:
    """Decode LIS bytes: UTF-8 (with or without a BOM) first, then cp1252.

    RECON found every file UTF-8 with a BOM except legacy Bills.csv, which is cp1252 (Windows
    "smart quotes" and accented names). Trying UTF-8 first is safe: cp1252 text with any byte
    above 0x7F is almost never valid UTF-8, so the fallback triggers exactly when it should.
    Returns (text, encoding used).
    """
    try:
        return raw.decode("utf-8-sig"), "utf-8-sig"
    except UnicodeDecodeError:
        return raw.decode("cp1252"), "cp1252"


# --- Fetch one LIS file -------------------------------------------------------------------------


@dataclass
class FetchResult:
    source: SourceFile
    status: int
    changed: bool
    sha256: str | None
    archive_path: Path | None
    fetched_at: datetime
    manifest_entry: dict[str, Any] = field(default_factory=dict)


def fetch_file(
    client: PoliteClient,
    source: SourceFile,
    *,
    force: bool = False,
    now: Callable[[], datetime] | None = None,
) -> FetchResult:
    """Fetch one LIS file, archive it if its content is new, and log the fetch in the manifest.

    `force` drops the conditional headers (the body is still deduplicated by hash). `now` is the
    clock; it defaults to `utc_now`, looked up at call time so tests can replace it.
    """
    now = now or utc_now
    prev = last_entry(source.url)
    prev_changed = last_entry(source.url, changed_only=True)
    headers: dict[str, str] = {}
    if prev and not force:
        if prev.get("etag"):
            headers["If-None-Match"] = prev["etag"]
        if prev.get("last_modified"):
            headers["If-Modified-Since"] = prev["last_modified"]

    fetched_at = now()
    resp = client.get(source.url, headers=headers)
    entry: dict[str, Any] = {
        "url": source.url,
        "source_era": source.era.value,
        "session_code": source.session_code,
        "file": source.file,
        "fetched_at_utc": fetched_at.isoformat().replace("+00:00", "Z"),
        "status": resp.status_code,
        "etag": resp.headers.get("etag") or (prev or {}).get("etag"),
        "last_modified": resp.headers.get("last-modified") or (prev or {}).get("last_modified"),
        "sha256": None,
        "bytes": 0,
        "encoding": None,
        "changed": False,
        "archive_path": None,
    }

    if resp.status_code == 304:
        # Unchanged: carry the last known hash forward so the manifest line is self-contained.
        entry["sha256"] = (prev_changed or {}).get("sha256")
        entry["bytes"] = (prev_changed or {}).get("bytes", 0)
        entry["encoding"] = (prev_changed or {}).get("encoding")
        entry["archive_path"] = (prev_changed or {}).get("archive_path")
        append_manifest(entry)
        log.info("unchanged session_code=%s file=%s status=304", source.session_code, source.file)
        return FetchResult(source, 304, False, entry["sha256"], None, fetched_at, entry)

    if resp.status_code == 404 and source.optional:
        append_manifest(entry)
        log.info("absent session_code=%s file=%s status=404", source.session_code, source.file)
        return FetchResult(source, 404, False, None, None, fetched_at, entry)

    if resp.status_code != 200:
        append_manifest(entry)
        raise FetchError(f"{redact(source.url)}: HTTP {resp.status_code}")

    try:
        body = check_csv_body(resp, source.url)
    except FetchError:
        entry["status"] = "rejected"
        append_manifest(entry)
        raise
    sha = hashlib.sha256(body).hexdigest()
    _, encoding = decode(body)
    entry.update(sha256=sha, bytes=len(body), encoding=encoding)

    if prev_changed and prev_changed.get("sha256") == sha:
        # Same bytes under a new ETag (or a forced refetch): nothing new to keep.
        entry["archive_path"] = prev_changed.get("archive_path")
        append_manifest(entry)
        log.info(
            "unchanged session_code=%s file=%s reason=same_sha256", source.session_code, source.file
        )
        return FetchResult(source, 200, False, sha, None, fetched_at, entry)

    path = archive_path(source, fetched_at, sha)
    write_once(path, body)
    entry["changed"] = True
    entry["archive_path"] = path.relative_to(settings.raw_dir()).as_posix()
    append_manifest(entry)
    log.info(
        "archived session_code=%s file=%s bytes=%d sha256=%s",
        source.session_code,
        source.file,
        len(body),
        sha[:12],
    )
    return FetchResult(source, 200, True, sha, path, fetched_at, entry)


# --- Parsing (D-30) -----------------------------------------------------------------------------


class ParseError(ValueError):
    """The file cannot be read as the CSV its contract describes."""


@dataclass
class Repair:
    """One named fix for a quoting defect that RECON documented, and how often it was applied."""

    name: str
    description: str
    pattern: re.Pattern[str]
    replacement: str


# The only repairs we make. Each fixes a defect RECON found in real files ("Data quality"); any
# other malformed line fails the strict parse below and therefore fails the contract.
REPAIRS: dict[str, Repair] = {
    "sponsors_patron_type_quote": Repair(
        name="sponsors_patron_type_quote",
        description=(
            'Sponsors rows in both eras end with `"1" - Chief Patron` (legacy: `"1001" - ...`): '
            'only the number is quoted. Rewritten to `"1 - Chief Patron"`.'
        ),
        # (?=\r?$): legacy files end lines with CRLF, and `$` alone does not match before `\r`.
        pattern=re.compile(r',"(\d+)" - ([^",\r\n]*)(?=\r?$)', re.MULTILINE),
        replacement=r',"\1 - \2"',
    ),
    "summaries_sumtext_class_quote": Repair(
        name="summaries_sumtext_class_quote",
        description=(
            'Summaries HTML contains `<p class="sumtext">` inside a quoted field without '
            "doubling the quotes (blob 2024 copy). Rewritten to the escaped form."
        ),
        pattern=re.compile(r'<p class="sumtext">'),
        replacement='<p class=""sumtext"">',
    ),
}


@dataclass
class ParsedCSV:
    header: list[str] | None  # normalized names; None for headerless files (Vote)
    rows: list[list[str]]
    encoding: str
    physical_lines: int
    repairs: dict[str, int]


def normalize_header(name: str) -> str:
    """Strip spaces and quotes from a header name.

    The blob writes some headers as `"HST_BILNO", "HST_REFID"`: the space before the quote makes
    a plain CSV reader keep the quotes as part of the name (RECON, "Header quoting").
    """
    return name.strip().strip('"').strip()


def parse_csv(
    raw: bytes,
    *,
    has_header: bool = True,
    repairs: list[str] | None = None,
    expected_width: int | None = None,
) -> ParsedCSV:
    """Parse LIS CSV bytes strictly, after applying only the named repairs.

    Row-count reconciliation: Python's csv module in `strict` mode raises on any quote it cannot
    place, so a file either parses cleanly or fails. After parsing, every data row must have the
    header's width (or `expected_width`); a row of another width means a defect we have not
    documented, and it fails rather than being silently padded or dropped. The physical line
    count, the record count and the repair counts are all returned and logged, so the numbers
    can be compared: physical lines = records + lines inside multi-line (quoted) fields.
    """
    text, encoding = decode(raw)
    counts: dict[str, int] = {}
    for name in repairs or []:
        rep = REPAIRS[name]
        text, n = rep.pattern.subn(rep.replacement, text)
        counts[name] = n
        if n:
            log.info("repair name=%s count=%d", name, n)

    physical_lines = len(text.splitlines())
    header: list[str] | None = None
    body = text
    if has_header:
        first, _, body = text.partition("\n")
        header_cells = next(csv.reader([first.rstrip("\r")], skipinitialspace=True), [])
        header = [normalize_header(h) for h in header_cells]

    try:
        rows = [r for r in csv.reader(io.StringIO(body, newline=""), strict=True) if r]
    except csv.Error as exc:
        raise ParseError(f"CSV quoting error: {exc}") from None

    width = expected_width or (len(header) if header else None)
    if width is not None:
        bad = [(i, len(r)) for i, r in enumerate(rows) if len(r) != width]
        if bad:
            sample = ", ".join(f"row {i + 1}: {w} fields" for i, w in bad[:5])
            raise ParseError(
                f"{len(bad)} of {len(rows)} rows do not have {width} fields ({sample})"
            )
    return ParsedCSV(header, rows, encoding, physical_lines, counts)


# --- Dates: one explicit parser per era ---------------------------------------------------------

# Formats RECON found (Schema matrix, "Date formats"). Never guessed: a value that does not fit
# its era's format is a contract failure.
DATE_FORMATS: dict[Era, str] = {
    Era.LIS_LEGACY: "%m/%d/%y",  # 01/03/22
    Era.LIS_BLOB: "%m/%d/%Y",  # 1/3/2025 (no zero padding; strptime accepts both)
    Era.LEGISCAN: "%Y-%m-%d",
}
# VoteStatements carries a time of day in both eras (ISO), the one exception to the per-era rule.
DATETIME_FORMAT_ISO = "%Y-%m-%dT%H:%M:%S"


def parse_date(value: str, fmt: str) -> date | None:
    value = value.strip()
    if not value:
        return None
    return datetime.strptime(value, fmt).date()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
