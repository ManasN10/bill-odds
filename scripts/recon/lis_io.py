"""Small readers shared by the recon analysis scripts (not the Phase 1 ingestion package).

LIS files differ by era (see docs/RECON.md): legacy Bills.csv is cp1252, everything else is
UTF-8 with a BOM; dates come as MM/DD/YY (legacy), ISO datetimes (blob 2024) or M/D/YYYY
(blob 2025+). These helpers hide those differences so analysis scripts stay short.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime
from pathlib import Path

from common import RAW_DIR

DATE_FORMATS = ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d")


def parse_date(s: str | None) -> date | None:
    """Parse any LIS date format seen so far; None for blanks and unparseable values."""
    s = (s or "").strip()
    if not s:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def find_file(source: str, session: str, stem: str) -> Path | None:
    """Locate a raw file by its stem, case-insensitively (BILLS.CSV, Bills.csv, ...)."""
    folder = RAW_DIR / source / session
    if not folder.exists():
        return None
    for f in folder.iterdir():
        if f.stem.lower() == stem.lower() and f.suffix.lower() == ".csv":
            return f
    return None


def read_csv(path: Path) -> list[dict[str, str]]:
    """Read a LIS CSV: utf-8-sig first, cp1252 as the fallback. Header names are stripped."""
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    reader = csv.reader(io.StringIO(text, newline=""))
    header = [h.strip().strip('"').strip() for h in next(reader)]
    return [dict(zip(header, row, strict=False)) for row in reader]


def load(source: str, session: str, stem: str) -> list[dict[str, str]]:
    path = find_file(source, session, stem)
    return read_csv(path) if path else []
