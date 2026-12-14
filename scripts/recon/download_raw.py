"""Task 3a: download the raw LIS files chosen for profiling into data/raw/ (gitignored).

Reads docs/recon/availability.csv (written by probe_availability.py) and downloads every file
that answered 200 for the requested sessions. Layout:

    data/raw/<source>/<session_code>/<file name as served>

A small manifest (data/raw/_manifest.json) keeps each file's ETag and Last-Modified so a rerun
sends conditional GETs and skips files that have not changed (HTTP 304).

Raw files must never be committed or republished: the LIS terms do not approve
redistributing the original CSV files.

Usage:
    uv run python scripts/recon/download_raw.py --plan            # print sizes, download nothing
    uv run python scripts/recon/download_raw.py                   # default session set
    uv run python scripts/recon/download_raw.py --sessions blob:20271 legacy:20241
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict

from common import RAW_DIR, RECON_DIR, PoliteClient


def default_targets(rows: list[dict]) -> set[tuple[str, str]]:
    """The session set named in the Phase 0 prompt.

    * new LIS: 20251, 20261, 20262, 20271 (plus any other blob session found, since the blob
      is the production source and its era boundary matters);
    * legacy: every regular session (type 1), plus 2020 and 2021 Special Session I.
    """
    targets = set()
    for r in rows:
        if r["status"] != "200":
            continue
        if r["source"] == "blob":
            targets.add(("blob", r["session_code"]))
        elif r["source"] == "legacy" and (
            r["session_type"] == "1" or r["session_code"] in {"20202", "20212"}
        ):
            targets.add(("legacy", r["session_code"]))
    return targets


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true", help="print the plan and sizes only")
    ap.add_argument("--sessions", nargs="*", help="source:session_code pairs")
    args = ap.parse_args()

    with (RECON_DIR / "availability.csv").open() as fh:
        rows = list(csv.DictReader(fh))

    targets = (
        {tuple(s.split(":")) for s in args.sessions} if args.sessions else default_targets(rows)
    )

    # One URL per (source, session, file): for blob, prefer the canonical UPPER.CSV spelling.
    chosen: dict[tuple[str, str, str], dict] = {}
    rank = {"UPPER.CSV": 0, "Title.csv": 1, "Title.CSV": 2, "lower.csv": 3}
    for r in rows:
        key = (r["source"], r["session_code"], r["file"])
        if r["status"] != "200" or (r["source"], r["session_code"]) not in targets:
            continue
        old = chosen.get(key)
        if old is None or rank.get(r["variant"], 9) < rank.get(old["variant"], 9):
            chosen[key] = r

    by_session: dict[tuple[str, str], int] = defaultdict(int)
    for (src, code, _), r in chosen.items():
        by_session[(src, code)] += int(r["size_bytes"] or 0)
    total = sum(by_session.values())
    for (src, code), n in sorted(by_session.items()):
        print(f"plan source={src} session={code} mb={n / 1e6:.1f}")
    print(f"plan files={len(chosen)} total_mb={total / 1e6:.1f}")
    if args.plan:
        return

    manifest_path = RAW_DIR / "_manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    client = PoliteClient(min_interval=1.1, timeout=300.0)
    try:
        for (src, code, _), r in sorted(chosen.items()):
            name = r["url"].rsplit("/", 1)[1]
            dest = RAW_DIR / src / code / name
            prev = manifest.get(r["url"], {}) if dest.exists() else {}
            status, n, validators = client.download(
                r["url"], dest, etag=prev.get("etag"), last_modified=prev.get("last_modified")
            )
            if status == 200:
                manifest[r["url"]] = {
                    "path": str(dest.relative_to(RAW_DIR)),
                    "etag": validators["etag"],
                    "last_modified": validators["last_modified"],
                    "bytes": n,
                }
            print(
                f"get source={src} session={code} file={name} status={status} bytes={n}",
                file=sys.stderr,
                flush=True,
            )
    finally:
        client.close()
        tmp = manifest_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(manifest, indent=1, sort_keys=True))
        tmp.replace(manifest_path)


if __name__ == "__main__":
    main()
