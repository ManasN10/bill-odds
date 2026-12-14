"""Task 2 follow-up: did the Internet Archive keep copies of the legacy LIS CSV files?

Also records what the documented legacy path on lis.virginia.gov returns today
(docs/recon/legacy_host_check.csv), since only legacylis.virginia.gov was probed in bulk.

One metadata query per host to the Wayback Machine CDX index (no files are downloaded). Writes
docs/recon/wayback_csv_sessions.csv: host, session folder, number of archived file URLs.

Usage:  uv run python scripts/recon/wayback_check.py
"""

from __future__ import annotations

import csv
from collections import Counter

from common import RECON_DIR, PoliteClient

HOSTS = ["lis.virginia.gov", "legacylis.virginia.gov"]
CDX = "https://web.archive.org/cdx/search/cdx"


def main() -> None:
    client = PoliteClient(min_interval=2.0, timeout=180.0)
    rows = []
    try:
        for host in HOSTS:
            url = (
                f"{CDX}?url={host}/SiteInformation/csv/&matchType=prefix"
                "&fl=original,timestamp,statuscode&filter=statuscode:200&collapse=urlkey&limit=5000"
            )
            resp = client.request("GET", url)
            resp.raise_for_status()
            folders = Counter()
            for line in resp.text.splitlines():
                original = line.split(" ")[0]
                parts = original.rstrip("/").split("/")
                if len(parts) >= 2:
                    folders[parts[-2]] += 1
            for folder, n in sorted(folders.items()):
                rows.append({"host": host, "session_folder": folder, "archived_file_urls": n})
            print(
                f"wayback host={host} urls={sum(folders.values())} "
                f"folders={dict(sorted(folders.items()))}"
            )
    finally:
        client.close()
    client = PoliteClient(min_interval=1.1)
    try:
        url = "https://lis.virginia.gov/SiteInformation/csv/241/History.csv"
        r = client.head(url)
        host_rows = [
            {"url": url, "status": r.status_code, "location": r.headers.get("location", "")}
        ]
        print(
            f"legacy_path_on_lis_host status={r.status_code} "
            f"location={r.headers.get('location', '')}"
        )
    finally:
        client.close()
    with (RECON_DIR / "legacy_host_check.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["url", "status", "location"])
        w.writeheader()
        w.writerows(host_rows)
    with (RECON_DIR / "wayback_csv_sessions.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["host", "session_folder", "archived_file_urls"])
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    main()
