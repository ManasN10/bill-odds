"""Task 3c: build the schema matrix (file x era -> columns) from docs/recon/schemas/.

Writes docs/recon/schema_matrix.md: one row per file, the legacy and new column lists, and the
differences (added, dropped, renamed) so Phase 1 staging can map both eras onto one schema.
A rename is a dropped and an added column whose names match after lower-casing and removing
non-letters, or a known spelling fix (COMMITTE_NUMBER -> COMMITTEE_NUMBER).

Usage:  uv run python scripts/recon/schema_matrix.py
"""

from __future__ import annotations

import json
import re

from common import RECON_DIR


def key(c: str) -> str:
    return re.sub(r"[^a-z]", "", c.lower()).replace("committe", "committee").replace("eee", "ee")


def main() -> None:
    root = RECON_DIR / "schemas"
    files = sorted({p.stem for p in root.glob("*/*.json")})
    lines = [
        "| File | Legacy (2022-2024) columns | New LIS blob (2024-2027) columns | Differences |",
        "|---|---|---|---|",
    ]
    for f in files:
        cols = {}
        sessions = {}
        for era in ("legacy", "new"):
            p = root / era / f"{f}.json"
            if not p.exists():
                cols[era], sessions[era] = None, []
                continue
            d = json.loads(p.read_text())
            variants = d["header_variants"]
            cols[era] = variants[-1]["columns"]
            sessions[era] = d["sessions"]
            if len(variants) > 1:
                cols[era + "_variants"] = len(variants)
        lc, nc = cols["legacy"], cols["new"]
        if f == "Vote":
            # Vote.csv has no header row in either era: each row is a vote id followed by
            # (member id, vote) pairs, so "columns" here would just be the first record.
            lines.append(
                "| Vote | (no header) vote_id, then member_id, vote pairs; width varies by row "
                "| (no header) same layout; first line is a stray token such as `10458X` "
                "| headerless in both eras; vote ids change format (see Data quality) |"
            )
            continue
        quoted = [c for c in (nc or []) if c != c.strip().strip('"')]
        if quoted:
            # A malformed header (`"A", "B"`: a space before the quote) leaves quotes in names.
            nc = [c.strip().strip('"') for c in nc]
        if lc is None or nc is None:
            diff = "legacy only" if nc is None else "new only"
        else:
            added = [c for c in nc if c not in lc]
            dropped = [c for c in lc if c not in nc]
            renames = [(o, n) for o in dropped for n in added if key(o) == key(n)]
            for o, n in renames:
                added.remove(n)
                dropped.remove(o)
            parts = [f"renamed `{o}` -> `{n}`" for o, n in renames]
            parts += [f"added `{c}`" for c in added] + [f"dropped `{c}`" for c in dropped]
            if quoted:
                parts.append("header quoting defect: a space before each opening quote")
            diff = "; ".join(parts) or "same"

        def fmt(c, era, sessions=sessions):
            if c is None:
                return "(absent)"
            n = len(c)
            shown = ", ".join(c) if n <= 8 else ", ".join(c[:6]) + f", ... ({n} columns)"
            return f"{shown} [{', '.join(sessions[era])}]"

        lines.append(f"| {f} | {fmt(lc, 'legacy')} | {fmt(nc, 'new')} | {diff} |")
    out = RECON_DIR / "schema_matrix.md"
    out.write_text("\n".join(lines) + "\n")
    print(f"wrote {out} files={len(files)}")


if __name__ == "__main__":
    main()
