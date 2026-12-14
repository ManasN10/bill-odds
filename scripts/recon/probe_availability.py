"""Task 2: which LIS files exist, for which sessions? Writes docs/recon/availability.csv.

Probes with HEAD requests only (no data downloaded), at most one request per second per host.

* New LIS (Azure blob): years 2016-2027 x session types 1-3 x 15 files. Blob names are
  case-sensitive, so for sessions that exist we also try other spellings of each file name
  and record every spelling that answers 200.
* Legacy LIS: session numbers YY1..YY3 for 1994-2024 x 17 files. For years before 2006
  (outside the range the plan asked about) we probe Bills.csv first and only probe the
  remaining files if the session exists.

Usage:  uv run python scripts/recon/probe_availability.py
"""

from __future__ import annotations

import csv
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from common import (
    BLOB_BASE,
    LEGACY_BASE,
    LEGACY_FILES,
    NEW_FILES,
    RECON_DIR,
    PoliteClient,
)

FIELDS = [
    "source",
    "session_code",
    "year",
    "session_type",
    "file",
    "variant",
    "url",
    "status",
    "size_bytes",
    "last_modified",
    "etag",
    "content_md5",
    "location",
    "probed_at_utc",
]


def _row(source, session_code, year, stype, file, variant, url, resp):
    h = resp.headers
    return {
        "source": source,
        "session_code": session_code,
        "year": year,
        "session_type": stype,
        "file": file,
        "variant": variant,
        "url": url,
        "status": resp.status_code,
        "size_bytes": h.get("content-length", "") if resp.status_code == 200 else "",
        "last_modified": h.get("last-modified", ""),
        "etag": h.get("etag", ""),
        "content_md5": h.get("content-md5", ""),
        "location": h.get("location", ""),
        "probed_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def probe_blob(client: PoliteClient) -> list[dict]:
    rows = []
    for year in range(2016, 2028):
        for stype in (1, 2, 3):
            code = f"{year}{stype}"
            session_exists = False
            for f in NEW_FILES:
                url = f"{BLOB_BASE}/{code}/{f.upper()}.CSV"
                r = client.head(url)
                rows.append(_row("blob", code, year, stype, f, "UPPER.CSV", url, r))
                session_exists |= r.status_code == 200
                print(f"blob {code} {f} {r.status_code}", file=sys.stderr, flush=True)
            if not session_exists:
                continue
            # Case variants: is there a second copy under another spelling (possibly fresher)?
            for f in NEW_FILES:
                for variant, name in (
                    ("Title.csv", f"{f}.csv"),
                    ("Title.CSV", f"{f}.CSV"),
                    ("lower.csv", f"{f.lower()}.csv"),
                ):
                    url = f"{BLOB_BASE}/{code}/{name}"
                    r = client.head(url)
                    rows.append(_row("blob", code, year, stype, f, variant, url, r))
    return rows


def probe_legacy(client: PoliteClient) -> list[dict]:
    rows = []
    for year in range(1994, 2025):
        yy = f"{year % 100:02d}"
        for stype in (1, 2, 3):
            num = f"{yy}{stype}"
            code = f"{year}{stype}"
            files = list(LEGACY_FILES)
            if year < 2006:
                # Outside the requested range: check Bills.csv first, expand only if present.
                url = f"{LEGACY_BASE}/{num}/Bills.csv"
                r = client.head(url)
                rows.append(_row("legacy", code, year, stype, "Bills.csv", num, url, r))
                print(f"legacy {num} Bills.csv {r.status_code}", file=sys.stderr, flush=True)
                if r.status_code != 200:
                    continue
                files.remove("Bills.csv")
            for f in files:
                url = f"{LEGACY_BASE}/{num}/{f}"
                r = client.head(url)
                rows.append(_row("legacy", code, year, stype, f, num, url, r))
                print(f"legacy {num} {f} {r.status_code}", file=sys.stderr, flush=True)
    return rows


def main() -> None:
    client = PoliteClient(min_interval=1.1)
    try:
        # Two hosts in parallel; each host still sees <= 1 request per 1.1 s.
        with ThreadPoolExecutor(max_workers=2) as pool:
            blob_f = pool.submit(probe_blob, client)
            legacy_f = pool.submit(probe_legacy, client)
            rows = blob_f.result() + legacy_f.result()
    finally:
        client.close()
    RECON_DIR.mkdir(parents=True, exist_ok=True)
    out = RECON_DIR / "availability.csv"
    rows.sort(key=lambda r: (r["source"], r["session_code"], r["file"], r["variant"]))
    with out.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {out} rows={len(rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
