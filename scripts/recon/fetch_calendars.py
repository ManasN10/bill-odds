"""Task 8: download the DLS session calendar PDFs (one per year) into data/raw/dls/.

URL pattern from the Phase 0 plan: https://dls.virginia.gov/pubs/calendar/cal{YYYY}_2.pdf
These are public documents, but they live next to the raw LIS files so the repo stays small.

Usage:  uv run python scripts/recon/fetch_calendars.py [first_year] [last_year]
"""

from __future__ import annotations

import sys

from common import RAW_DIR, PoliteClient


def main() -> None:
    first, last = (int(a) for a in (sys.argv[1:3] or ["2006", "2027"]))
    client = PoliteClient(min_interval=1.1)
    try:
        for year in range(first, last + 1):
            for suffix in ("_2", ""):
                url = f"https://dls.virginia.gov/pubs/calendar/cal{year}{suffix}.pdf"
                status, n, _ = client.download(url, RAW_DIR / "dls" / f"cal{year}{suffix}.pdf")
                print(f"calendar year={year} url={url} status={status} bytes={n}")
                if status == 200:
                    break
    finally:
        client.close()


if __name__ == "__main__":
    main()
