"""Task 8: turn the DLS session-calendar PDFs into one row per calendar day with its text.

The PDFs are month grids. Plain text extraction interleaves the seven columns, so this script
uses word positions instead (pdfplumber):

  1. the weekday header row (SUNDAY ... SATURDAY) is found on each page;
  2. day numbers are tokens of 1-2 digits, usually followed by "(n)", the session day;
  3. a word belongs to the cell whose column starts at or left of the word, and whose
     day-number row is the closest one above the word.

Output: docs/recon/calendar_days.csv (year, date, session_day, text). Key dates are then
picked out by keyword in build_calendar.py, and checked against History.csv.

Usage:  uv run --with pdfplumber python scripts/recon/parse_calendars.py
"""

from __future__ import annotations

import csv
import re
from datetime import date
from pathlib import Path

import pdfplumber
from common import RAW_DIR, RECON_DIR

MONTHS = {
    m: i + 1
    for i, m in enumerate(
        ["JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST"]
        + ["SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER"]
    )
}
DAYNUM = re.compile(r"^\d{1,2}$")
SESSDAY = re.compile(r"^\((\d{1,2})\)$")


def parse_page(page, year: int) -> list[dict]:
    words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
    month = None
    for w in words:
        if w["text"].upper().strip(",") in MONTHS and w["top"] < 80:
            month = MONTHS[w["text"].upper().strip(",")]
            break
    if month is None:
        return []
    header = [
        w
        for w in words
        if w["text"].upper() in ("SUNDAY", "SATURDAY", "WEDNESDAY", "SUN", "SAT", "WED")
    ]
    if not header:
        return []
    header_top = min(w["top"] for w in header)

    # Day-number tokens: digits below the header, optionally followed by "(n)" on the same line.
    cells = []
    for i, w in enumerate(words):
        if w["top"] <= header_top + 5 or not DAYNUM.match(w["text"]):
            continue
        nxt = words[i + 1] if i + 1 < len(words) else None
        sday = None
        if nxt and SESSDAY.match(nxt["text"]) and abs(nxt["top"] - w["top"]) < 5:
            sday = int(SESSDAY.match(nxt["text"]).group(1))
        cells.append({"day": int(w["text"]), "x": w["x0"], "top": w["top"], "sday": sday, "id": i})
    # Only keep numbers that sit on a "row" with other day numbers (filters times like "5:00").
    rows = {}
    for c in cells:
        rows.setdefault(round(c["top"] / 4), []).append(c)
    cells = [c for grp in rows.values() if len(grp) >= 2 or grp[0]["sday"] for c in grp]
    if not cells:
        return []
    col_x = sorted({round(c["x"]) for c in cells})

    texts: dict[int, list[str]] = {c["id"]: [] for c in cells}
    cell_ids = {c["id"] for c in cells}
    sday_ids = {c["id"] + 1 for c in cells if c["sday"]}
    for i, w in enumerate(words):
        if w["top"] <= header_top + 5 or i in cell_ids or i in sday_ids:
            continue
        cands = [c for c in cells if c["top"] <= w["top"] + 2 and c["x"] <= w["x0"] + 6]
        if not cands:
            continue
        row_top = max(c["top"] for c in cands)
        same_row = [c for c in cands if abs(c["top"] - row_top) < 4]
        cell = max(same_row, key=lambda c: c["x"])
        texts[cell["id"]].append(w["text"])
    out = []
    for c in cells:
        try:
            d = date(year, month, c["day"])
        except ValueError:
            continue
        out.append(
            {
                "year": year,
                "date": d.isoformat(),
                "session_day": c["sday"] or "",
                "text": " ".join(texts[c["id"]]),
            }
        )
    _ = col_x
    return out


def footer_lines(pdf) -> list[str]:
    lines = []
    for page in pdf.pages:
        for line in (page.extract_text() or "").splitlines():
            if re.search(r"Reconvened|Prefiling|Special Session", line, re.I):
                lines.append(line.strip())
    return lines


def main() -> None:
    rows, notes = [], []
    for pdf_path in sorted((RAW_DIR / "dls").glob("cal*.pdf")):
        year = int(re.search(r"cal(\d{4})", pdf_path.name).group(1))
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                rows.extend(parse_page(page, year))
            for line in footer_lines(pdf):
                notes.append({"year": year, "line": line})
    rows.sort(key=lambda r: r["date"])
    with (RECON_DIR / "calendar_days.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["year", "date", "session_day", "text"])
        w.writeheader()
        w.writerows(rows)
    with (RECON_DIR / "calendar_notes.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["year", "line"])
        w.writeheader()
        w.writerows(notes)
    print(f"calendar_days rows={len(rows)} notes={len(notes)}")


if __name__ == "__main__":
    Path(RECON_DIR).mkdir(parents=True, exist_ok=True)
    main()
