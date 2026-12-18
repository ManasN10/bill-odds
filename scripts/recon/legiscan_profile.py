"""Profile archived LegiScan datasets to answer the Phase 1 questions in RECON's LegiScan section.

Reads every dataset ZIP under data/raw/legiscan/<session_code>/ (the newest per session) and
writes docs/recon/legiscan_profile.json: counts and field inventories only, no record text.

Questions it answers, per session:
* layout: folders in the ZIP and files per folder;
* fields: for each object (bill, person, roll_call) and each nested list, every key with its JSON
  types and the share of records where it is missing, null or empty;
* history order: is there a sequence field, and does list order ever go back in date?
* roll calls: committee or floor, judged from the `desc` text;
* "Placed on ... Agenda" actions: how many, in which sessions;
* text: which text types exist (introduced? prefiled?) and on how many bills;
* people: party, role and district coverage.

Usage:
    uv run python scripts/recon/legiscan_profile.py            # every archived session
    uv run python scripts/recon/legiscan_profile.py 20201      # one session
"""

from __future__ import annotations

import json
import re
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RAW = REPO / "data" / "raw" / "legiscan"
OUT = REPO / "docs" / "recon" / "legiscan_profile.json"

NESTED = [
    "progress",
    "referrals",
    "history",
    "sponsors",
    "sasts",
    "subjects",
    "texts",
    "votes",
    "amendments",
    "supplements",
    "calendar",
    "committee",
]


def _kind(v: object) -> str:
    if v is None:
        return "null"
    return {bool: "bool", int: "int", float: "float", str: "str", list: "list", dict: "dict"}[
        type(v)
    ]


def _empty(v: object) -> bool:
    return v is None or v == "" or v == [] or v == {} or v == 0 and False


class FieldStats:
    """Per-key type counts and empty counts across a set of JSON objects."""

    def __init__(self) -> None:
        self.n = 0
        self.types: dict[str, Counter] = defaultdict(Counter)
        self.empty: Counter = Counter()

    def add(self, obj: dict) -> None:
        self.n += 1
        for k, v in obj.items():
            self.types[k][_kind(v)] += 1
            if v is None or v == "" or v == [] or v == {}:
                self.empty[k] += 1

    def report(self) -> dict:
        return {
            "records": self.n,
            "fields": {
                k: {
                    "types": dict(self.types[k]),
                    "present_share": round(sum(self.types[k].values()) / self.n, 4),
                    "empty_share": round(self.empty[k] / self.n, 4),
                }
                for k in sorted(self.types)
            },
        }


# Committee actions are recognisable by their wording (the same as LIS History); every other roll
# call is a floor vote: passage, "VOTE: Block Vote Passage", "Constitutional reading dispensed",
# concurrence, veto override and so on.
ROLL_KIND = [
    ("subcommittee", re.compile(r"^\s*subcommittee", re.I)),
    (
        "committee",
        re.compile(
            r"^\s*(reported|rereferred|continued|passed by indefinitely|incorporated|"
            r"laid on the table|tabled|failed to report|stricken|left in|"
            r"committee (?:recommends|failed)|recommend)",
            re.I,
        ),
    ),
]


def roll_kind(desc: str) -> str:
    # "House: Subcommittee recommends ..." -> subcommittee;
    # "Senate: Passed Senate (40-Y 0-N)" -> floor
    body = desc.split(":", 1)[-1]
    for name, pat in ROLL_KIND:
        if pat.search(body):
            return name
    return "floor"


def profile(session_code: str, path: Path) -> dict:
    zf = zipfile.ZipFile(path)
    names = zf.namelist()
    folders = Counter(Path(n).parent.name for n in names if n.endswith(".json"))
    other_files = sorted({Path(n).name for n in names if not n.endswith(".json")})

    bills, people, rolls = FieldStats(), FieldStats(), FieldStats()
    nested = {k: FieldStats() for k in NESTED}
    roll_votes = FieldStats()
    hist_backwards_bills = 0
    hist_backwards_pairs = 0
    hist_total = 0
    bills_with_history = 0
    agenda_actions = 0
    text_types: Counter = Counter()
    bills_with_intro_text = 0
    roll_kinds: Counter = Counter()
    roll_chambers: Counter = Counter()
    bill_types: Counter = Counter()
    bill_prefix: Counter = Counter()
    people_party: Counter = Counter()
    people_role: Counter = Counter()
    people_missing = Counter()
    sponsor_party_missing = 0
    sponsor_n = 0
    bills_vote_refs = 0

    for n in sorted(names):
        if not n.endswith(".json"):
            continue
        folder = Path(n).parent.name
        obj = json.loads(zf.read(n))
        if folder == "bill":
            b = obj["bill"]
            bills.add(b)
            bill_types[str(b.get("bill_type"))] += 1
            bill_prefix[re.sub(r"\d+$", "", b.get("bill_number", ""))] += 1
            for k in NESTED:
                for item in b.get(k) or []:
                    if isinstance(item, dict):
                        nested[k].add(item)
            hist = b.get("history") or []
            hist_total += len(hist)
            if hist:
                bills_with_history += 1
            dates = [h.get("date", "") for h in hist]
            back = sum(1 for a, c in zip(dates, dates[1:], strict=False) if c < a)
            if back:
                hist_backwards_bills += 1
                hist_backwards_pairs += back
            agenda_actions += sum(
                1 for h in hist if re.search(r"Placed on .* Agenda", h.get("action", ""))
            )
            types = {t.get("type") for t in b.get("texts") or []}
            text_types.update(types)
            if types & {"Introduced", "Prefiled"}:
                bills_with_intro_text += 1
            for s in b.get("sponsors") or []:
                sponsor_n += 1
                if not s.get("party"):
                    sponsor_party_missing += 1
            bills_vote_refs += len(b.get("votes") or [])
        elif folder == "people":
            p = obj["person"]
            people.add(p)
            people_party[p.get("party") or "(empty)"] += 1
            people_role[p.get("role") or "(empty)"] += 1
            for k in ("party", "role", "district"):
                if not p.get(k):
                    people_missing[k] += 1
        elif folder == "vote":
            r = obj["roll_call"]
            rolls.add(r)
            roll_kinds[roll_kind(r.get("desc", ""))] += 1
            roll_chambers[r.get("chamber")] += 1
            for v in r.get("votes") or []:
                roll_votes.add(v)

    return {
        "session_code": session_code,
        "archive": path.relative_to(REPO).as_posix(),
        "zip_top_folder": sorted({n.split("/")[1] for n in names if n.count("/") >= 2}),
        "json_files_per_folder": dict(folders),
        "other_files": other_files,
        "bill": bills.report(),
        "bill_nested": {k: v.report() for k, v in nested.items() if v.n},
        "bill_types": dict(bill_types),
        "bill_number_prefixes": dict(bill_prefix),
        "person": people.report(),
        "roll_call": rolls.report(),
        "roll_call_votes": roll_votes.report(),
        "history": {
            "actions": hist_total,
            "bills_with_history": bills_with_history,
            "sequence_field_present": any(
                k in nested["history"].types for k in ("sequence", "seq", "order", "step")
            ),
            "bills_where_list_order_goes_back_in_date": hist_backwards_bills,
            "adjacent_pairs_going_back": hist_backwards_pairs,
            "placed_on_agenda_actions": agenda_actions,
        },
        "roll_calls": {
            "by_kind_from_desc": dict(roll_kinds),
            "by_chamber": dict(roll_chambers),
            "vote_refs_on_bills": bills_vote_refs,
        },
        "texts": {
            "types_by_bill_count": dict(text_types),
            "bills_with_introduced_or_prefiled_text": bills_with_intro_text,
        },
        "people": {
            "party": dict(people_party),
            "role": dict(people_role),
            "missing": dict(people_missing),
            "sponsor_entries": sponsor_n,
            "sponsor_entries_without_party": sponsor_party_missing,
        },
    }


def newest_zip(folder: Path) -> Path | None:
    zips = sorted(folder.glob("*.zip"))
    return zips[-1] if zips else None


def main() -> None:
    wanted = sys.argv[1:]
    results = {}
    if OUT.exists():
        results = json.loads(OUT.read_text())
    for folder in sorted(p for p in RAW.iterdir() if p.is_dir() and p.name.isdigit()):
        if wanted and folder.name not in wanted:
            continue
        z = newest_zip(folder)
        if z:
            results[folder.name] = profile(folder.name, z)
            h = results[folder.name]["history"]
            print(
                f"session={folder.name} bills={results[folder.name]['bill']['records']} "
                f"people={results[folder.name]['person']['records']} "
                f"rolls={results[folder.name]['roll_call']['records']} "
                f"hist={h['actions']} back_bills={h['bills_where_list_order_goes_back_in_date']} "
                f"agenda={h['placed_on_agenda_actions']}"
            )
    OUT.write_text(json.dumps(dict(sorted(results.items())), indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
