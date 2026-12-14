"""Task 2 follow-up: spellings the first probe did not try. Merges into availability.csv.

The first probe found that blob names are mixed-case per file (BILLS.CSV but Members.csv),
and it only tried other spellings for sessions where some UPPER.CSV file existed. This pass:

  * blob 2016-2023 x types 1-3: every file as Title.csv (older sessions might exist only
    under the Title.csv spelling);
  * blob sessions that exist: a few alternative names for the missing Section file.

Usage:  uv run python scripts/recon/probe_followup.py
"""

from __future__ import annotations

import csv
import sys

from common import BLOB_BASE, NEW_FILES, RECON_DIR, PoliteClient
from probe_availability import FIELDS, _row

SECTION_ALTERNATIVES = ["Sections.csv", "SECTIONS.CSV", "BillSection.csv", "BillSections.csv",
                        "section.CSV", "Section.Csv"]  # fmt: skip


def main() -> None:
    path = RECON_DIR / "availability.csv"
    with path.open() as fh:
        rows = list(csv.DictReader(fh))
    seen = {r["url"] for r in rows}
    existing = sorted(
        {r["session_code"] for r in rows if r["source"] == "blob" and r["status"] == "200"}
    )
    client = PoliteClient(min_interval=1.1)
    new = []
    try:
        for year in range(2016, 2024):
            for stype in (1, 2, 3):
                code = f"{year}{stype}"
                for f in NEW_FILES:
                    url = f"{BLOB_BASE}/{code}/{f}.csv"
                    if url in seen:
                        continue
                    r = client.head(url)
                    new.append(_row("blob", code, year, stype, f, "Title.csv", url, r))
                    print(f"blob {code} {f}.csv {r.status_code}", file=sys.stderr, flush=True)
        for code in existing:
            for name in SECTION_ALTERNATIVES:
                url = f"{BLOB_BASE}/{code}/{name}"
                if url in seen:
                    continue
                r = client.head(url)
                new.append(_row("blob", code, code[:4], code[4], "Section", name, url, r))
                print(f"blob {code} {name} {r.status_code}", file=sys.stderr, flush=True)
    finally:
        client.close()
    rows = [{k: str(v) for k, v in r.items()} for r in rows + new]
    rows.sort(key=lambda r: (r["source"], r["session_code"], r["file"], r["variant"]))
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)
    print(f"merged new={len(new)} total={len(rows)} hits={sum(r['status'] == '200' for r in new)}")


if __name__ == "__main__":
    main()
