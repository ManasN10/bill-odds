"""Write the synthetic test fixtures in tests/fixtures/. Rerunning gives byte-identical files.

Every fixture is invented: the shapes (headers, quoting, encodings, JSON layout) copy the real LIS
and LegiScan files as Phase 0 and Phase 1 found them, but no row comes from a real file. That
keeps the repository free of raw LIS data (invariant 6) while the tests still exercise the real
quirks: a UTF-8 BOM with CRLF line ends, cp1252 "smart quotes", the Sponsors quoting defect.

Usage: uv run python tests/fixtures/make_fixtures.py
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIS = HERE / "lis"
LEGISCAN = HERE / "legiscan"


def q(*cells: str) -> str:
    return ",".join(f'"{c}"' for c in cells)


def legacy_members() -> bytes:
    lines = [q("MBR_HOU", "MBR_MBRNO", "MBR_NAME", "MBR_MBRID")]
    for i in range(1, 81):
        house = "H" if i <= 60 else "S"
        lines.append(
            q(house, f"{house}{i:04d}", f"Example, Member {i:03d}".ljust(30), f"{house}{i} ")
        )
    return ("\ufeff" + "\r\n".join(lines) + "\r\n").encode("utf-8")


def legacy_committees() -> bytes:
    lines = [q("CHAMBER", "COM_NAME", "COM_COMNO")]
    for i in range(1, 16):
        house = "H" if i <= 8 else "S"
        lines.append(q(house, f"Example Committee {i}".ljust(40), f"{house}{i:02d}"))
    return ("\ufeff" + "\r\n".join(lines) + "\r\n").encode("utf-8")


def bills_cp1252() -> bytes:
    """Legacy Bills.csv is cp1252: curly quotes and accented letters are single bytes."""
    lines = [
        q("Bill_id", "Bill_description"),
        q("HB1", "Example bill; the \u201cshort\u201d title"),
        q("HB2", "Example bill; the patron\u2019s request"),
        q("SB3", "Example bill; Ca\u00f1on County"),
    ]
    return ("\r\n".join(lines) + "\r\n").encode("cp1252")


def blob_sponsors_defect() -> bytes:
    """New-era Sponsors: only the leading number of PATRON_TYPE is quoted (RECON, Data quality)."""
    lines = [
        q("MEMBER_NAME", "MEMBER_ID", "BILL_NUMBER", "PATRON_TYPE"),
        q("Example Member One".ljust(30), "H0001", "HB1") + ',"1" - Chief Patron',
        q("Example Member Two".ljust(30), "H0002", "HB1") + ',"2" - Chief Co-Patron',
    ]
    return ("\ufeff" + "\n".join(lines) + "\n").encode("utf-8")


def person(pid: int, party: str, role: str, district: str) -> dict:
    return {
        "people_id": pid,
        "person_hash": f"hash{pid}",
        "party_id": "1" if party == "D" else "2",
        "state_id": 46,
        "party": party,
        "role_id": 1 if role == "Rep" else 2,
        "role": role,
        "name": f"Example Person {pid}",
        "first_name": "Example",
        "middle_name": "",
        "last_name": f"Person{pid}",
        "suffix": "",
        "nickname": "",
        "district": district,
        "ftm_eid": 0,
        "votesmart_id": 0,
        "opensecrets_id": "",
        "knowwho_pid": 0,
        "ballotpedia": "",
        "committee_sponsor": 0,
        "committee_id": 0,
        "state_federal": 0,
    }


def bill(bill_id: int, number: str) -> dict:
    sponsor = {**person(1, "D", "Rep", "HD-001"), "sponsor_type_id": 1, "sponsor_order": 1}
    return {
        "bill_id": bill_id,
        "change_hash": "x",
        "session_id": 9999,
        "session": {
            "session_id": 9999,
            "state_id": 46,
            "year_start": 2027,
            "year_end": 2027,
            "prefile": 1,
            "sine_die": 0,
            "prior": 0,
            "special": 0,
            "session_tag": "Regular Session",
            "session_title": "2027 Regular Session",
            "session_name": "2027 Regular Session",
        },
        "url": "https://example.invalid/bill",
        "state_link": "https://example.invalid/lis",
        "completed": 0,
        "status": 1,
        "status_date": "2026-12-01",
        "progress": [{"date": "2026-12-01", "event": 1}],
        "state": "VA",
        "state_id": 46,
        "bill_number": number,
        "bill_type": "B",
        "bill_type_id": "1",
        "body": number[0],
        "body_id": 7,
        "current_body": "",
        "current_body_id": 0,
        "title": "Example title",
        "description": "Example description",
        "pending_committee_id": 0,
        "committee": [],
        "referrals": [
            {
                "date": "2026-12-01",
                "committee_id": 1,
                "chamber": "H",
                "chamber_id": 7,
                "name": "Example Committee",
            }
        ],
        "history": [
            {
                "date": "2026-12-01",
                "action": "Prefiled and ordered printed",
                "chamber": "H",
                "chamber_id": 7,
                "importance": 0,
            },
            {
                "date": "2026-12-01",
                "action": "Referred to Committee on Example",
                "chamber": "H",
                "chamber_id": 7,
                "importance": 1,
            },
        ],
        "sponsors": [sponsor],
        "sasts": [],
        "subjects": [],
        "texts": [
            {
                "doc_id": 1,
                "date": "2026-12-01",
                "type": "Prefiled",
                "type_id": 11,
                "mime": "text/html",
                "mime_id": 1,
                "url": "https://example.invalid/t",
                "state_link": "https://example.invalid/t",
                "text_size": 10,
                "text_hash": "h",
            }
        ],
        "votes": [],
        "amendments": [],
        "supplements": [],
        "calendar": [],
    }


def roll_call(rid: int, bill_id: int) -> dict:
    return {
        "roll_call_id": rid,
        "bill_id": bill_id,
        "date": "2026-12-02",
        "desc": "House: Subcommittee recommends reporting (5-Y 0-N)",
        "yea": 1,
        "nay": 1,
        "nv": 0,
        "absent": 0,
        "total": 2,
        "passed": 1,
        "chamber": "H",
        "chamber_id": 7,
        "votes": [
            {"people_id": 1, "vote_id": 1, "vote_text": "Yea"},
            {"people_id": 2, "vote_id": 2, "vote_text": "Nay"},
        ],
    }


def dataset_list() -> dict:
    def entry(sid: int, year: int, special: int, name: str, h: str) -> dict:
        return {
            "state_id": 46,
            "session_id": sid,
            "year_start": year,
            "year_end": year,
            "prefile": 0,
            "sine_die": 1,
            "prior": 1,
            "special": special,
            "session_tag": "x",
            "session_title": name,
            "session_name": name,
            "dataset_date": "2026-12-13",
            "dataset_hash": h,
            "dataset_size": 1,
            "dataset_size_csv": 1,
            "access_key": "ACCESSKEYEXAMPLE0001",
        }

    return {
        "status": "OK",
        "datasetlist": [
            entry(9999, 2027, 0, "2027 Regular Session", "hash-2027-a"),
            entry(9001, 2021, 0, "2021 Regular Session", "hash-2021-a"),
            entry(9002, 2021, 1, "2021 Special I", "hash-2021s1-a"),
            entry(9003, 2021, 1, "2021 Special II", "hash-2021s2-a"),
        ],
    }


def write_all(out: Path = HERE) -> list[Path]:
    """Write every fixture under `out` (default: this folder). Returns the paths written.

    `scripts/check_no_raw_data.py` calls this with a temporary folder: a CSV or LegiScan file
    under tests/fixtures/ is allowed only if this function reproduces it byte for byte, which
    proves it is synthetic and not a real LIS or LegiScan file dropped into the folder.
    """
    lis, legiscan = out / "lis", out / "legiscan"
    lis.mkdir(parents=True, exist_ok=True)
    legiscan.mkdir(parents=True, exist_ok=True)
    files: dict[Path, bytes] = {
        lis / "legacy_Members.csv": legacy_members(),
        lis / "legacy_Committees.csv": legacy_committees(),
        lis / "bills_cp1252.csv": bills_cp1252(),
        lis / "blob_Sponsors_defect.csv": blob_sponsors_defect(),
    }
    objs = {
        "bill_HB1.json": {"bill": bill(101, "HB1")},
        "bill_SB2.json": {"bill": bill(102, "SB2")},
        "person_1.json": {"person": person(1, "D", "Rep", "HD-001")},
        "person_2.json": {"person": person(2, "R", "Sen", "SD-002")},
        "roll_call_501.json": {"roll_call": roll_call(501, 101)},
        "dataset_list.json": dataset_list(),
    }
    for name, obj in objs.items():
        files[legiscan / name] = (json.dumps(obj, indent=1, sort_keys=True) + "\n").encode()
    for path, data in files.items():
        path.write_bytes(data)
    return list(files)


def main() -> None:
    write_all()


if __name__ == "__main__":
    main()
