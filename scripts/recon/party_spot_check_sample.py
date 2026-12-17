"""Draw the 10 members for the D-25 party spot-check (LegiScan vs the official rosters).

LIS files carry no party codes, so LegiScan's party values are checked by hand against the
official House and Senate member rosters. This script only draws the sample. Drawing it with
a fixed seed from a sorted list means anyone can rerun it and get the same 10 members, so
nobody can pick members after seeing which ones look right.

Sample design: 6 House and 4 Senate members from the 2027 Members.csv. A sample proportional
to chamber size (100 vs 40) would give only 3 senators; 4 gives the Senate, where the majority
is one seat (21-19), a little more weight.

Usage:  uv run python scripts/recon/party_spot_check_sample.py
Output: docs/recon/party_spot_check_sample.csv (member_id, chamber, name)
"""

from __future__ import annotations

import csv
import random

from common import RAW_DIR, RECON_DIR

SESSION_CODE = "20271"
SEED = 20271  # fixed so the sample is reproducible
PER_CHAMBER = {"H": 6, "S": 4}


def read_members(path) -> list[dict[str, str]]:
    """Members.csv rows as dicts, with the fixed-width name padding stripped."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [
            {
                "member_id": row["MBR_MBRNO"].strip(),
                "chamber": row["MBR_HOU"].strip(),
                "name": row["MBR_NAME"].strip(),
            }
            for row in csv.DictReader(f)
        ]


def draw_sample(members: list[dict[str, str]], seed: int) -> list[dict[str, str]]:
    """A stratified random sample: PER_CHAMBER members from each chamber, in member_id order."""
    rng = random.Random(seed)
    sample: list[dict[str, str]] = []
    for chamber, n in PER_CHAMBER.items():
        pool = sorted((m for m in members if m["chamber"] == chamber), key=lambda m: m["member_id"])
        sample.extend(sorted(rng.sample(pool, n), key=lambda m: m["member_id"]))
    return sample


def main() -> None:
    members = read_members(RAW_DIR / "blob" / SESSION_CODE / "Members.csv")
    sample = draw_sample(members, SEED)
    out = RECON_DIR / "party_spot_check_sample.csv"
    with open(out, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["member_id", "chamber", "name"])
        writer.writeheader()
        writer.writerows(sample)
    rel = out.relative_to(RECON_DIR.parents[1])
    print(f"members={len(members)} sample={len(sample)} seed={SEED} out={rel}")
    for m in sample:
        print(f"{m['member_id']} {m['chamber']} {m['name']}")


if __name__ == "__main__":
    main()
