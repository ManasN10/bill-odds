"""Tests for Phase 1 ingestion: fetching, archiving, parsing, contracts and bronze Parquet.

All tests run offline. A fake HTTP server (httpx.MockTransport) stands in for LIS and LegiScan,
and every test writes into its own temporary data folder (BILLODDS_DATA_DIR), never into the
real archive. Fixtures are synthetic; see tests/fixtures/README.md.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import zipfile
from pathlib import Path

import httpx
import pytest

from ingest import settings
from ingest.fetch import FetchError, PoliteClient, decode, fetch_file, parse_csv, read_manifest
from ingest.sources import (
    Era,
    LegiScanSession,
    SessionMappingError,
    lis_files,
    match_legiscan_sessions,
)
from ingest.validate import (
    SchemaContractError,
    check_table,
    load_contract,
    validate_file,
    validate_legiscan_dataset,
)

FIX = Path(__file__).parent / "fixtures"
FAKE_KEY = "FAKEKEY0123456789abcdefFAKEKEY"


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    """Every test gets an empty data tree and a fake LegiScan key."""
    monkeypatch.setenv("BILLODDS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LEGISCAN_API_KEY", FAKE_KEY)
    return tmp_path / "data"


class FakeServer:
    """A tiny stand-in for a web server: URL -> body, with ETag-based conditional GETs."""

    def __init__(self) -> None:
        self.files: dict[str, dict] = {}
        self.requests: list[httpx.Request] = []

    def put(self, url: str, body: bytes, etag: str, **headers: str) -> None:
        self.files[url] = {"body": body, "etag": etag, "headers": headers}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        f = self.files.get(str(request.url))
        if f is None:
            return httpx.Response(404, content=b"not found")
        if request.headers.get("if-none-match") == f["etag"]:
            return httpx.Response(304, headers={"etag": f["etag"]})
        headers = {
            "etag": f["etag"],
            "last-modified": "Wed, 16 Dec 2026 12:00:00 GMT",
            "content-type": "text/csv",
            **f["headers"],
        }
        return httpx.Response(200, headers=headers, content=f["body"])

    def client(self) -> PoliteClient:
        return PoliteClient(transport=httpx.MockTransport(self.handler), sleep=lambda s: None)


def _source(session: str = "20231", file: str = "Members"):
    return lis_files(session, [file])[0]


def _archived_files(root: Path) -> list[Path]:
    return sorted((root / "raw" / "lis").rglob("*.csv"))


# --- Unchanged content --------------------------------------------------------------------------


def test_unchanged_etag_creates_no_new_archive_file(isolated_data):
    server = FakeServer()
    src = _source()
    server.put(src.url, (FIX / "lis" / "legacy_Members.csv").read_bytes(), '"v1"')
    with server.client() as client:
        first = fetch_file(client, src)
        second = fetch_file(client, src)
    assert first.changed and not second.changed
    assert second.status == 304
    assert server.requests[1].headers["if-none-match"] == '"v1"'
    assert len(_archived_files(isolated_data)) == 1
    entries = read_manifest()
    assert [e["changed"] for e in entries] == [True, False]
    assert entries[1]["sha256"] == entries[0]["sha256"]


def test_same_content_under_new_etag_is_deduplicated_by_sha256(isolated_data):
    server = FakeServer()
    src = _source()
    body = (FIX / "lis" / "legacy_Members.csv").read_bytes()
    server.put(src.url, body, '"v1"')
    with server.client() as client:
        fetch_file(client, src)
        server.put(src.url, body, '"v2"')  # re-uploaded, same bytes
        again = fetch_file(client, src)
    assert again.status == 200 and not again.changed
    assert len(_archived_files(isolated_data)) == 1
    assert read_manifest()[-1]["etag"] == '"v2"'  # the new validator is remembered


def test_changed_content_is_archived_with_time_and_hash_in_the_name(isolated_data):
    server = FakeServer()
    src = _source()
    body = (FIX / "lis" / "legacy_Members.csv").read_bytes()
    server.put(src.url, body, '"v1"')
    with server.client() as client:
        r = fetch_file(client, src)
    sha = hashlib.sha256(body).hexdigest()
    assert r.archive_path.name.endswith(f"__{sha[:12]}.csv")
    assert r.archive_path.parent == isolated_data / "raw" / "lis" / "20231" / "Members"
    assert r.archive_path.read_bytes() == body


# --- Bad downloads ------------------------------------------------------------------------------


def test_html_error_page_with_status_200_raises_fetch_error(isolated_data):
    server = FakeServer()
    src = _source()
    server.put(
        src.url,
        b"<!DOCTYPE html><html><body>Runtime Error</body></html>",
        '"e"',
        **{"content-type": "text/html"},
    )
    with server.client() as client, pytest.raises(FetchError, match="HTML"):
        fetch_file(client, src)
    assert _archived_files(isolated_data) == []


def test_truncated_download_raises_and_archives_nothing(isolated_data):
    server = FakeServer()
    src = _source()
    body = (FIX / "lis" / "legacy_Members.csv").read_bytes()
    server.put(src.url, body[:100], '"t"', **{"content-length": str(len(body))})
    with server.client() as client, pytest.raises(FetchError, match="truncated"):
        fetch_file(client, src)
    assert _archived_files(isolated_data) == []
    assert read_manifest()[-1]["status"] == "rejected"


def test_empty_body_raises_fetch_error(isolated_data):
    server = FakeServer()
    src = _source()
    server.put(src.url, b"", '"x"')
    with server.client() as client, pytest.raises(FetchError, match="empty"):
        fetch_file(client, src)


def test_server_errors_are_retried_but_4xx_are_not():
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503) if calls["n"] < 3 else httpx.Response(200, content=b'"a"\n')

    with PoliteClient(transport=httpx.MockTransport(flaky), sleep=lambda s: None) as c:
        assert c.get("https://example.invalid/x").status_code == 200
    assert calls["n"] == 3

    calls["n"] = 0

    def forbidden(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(403)

    with PoliteClient(transport=httpx.MockTransport(forbidden), sleep=lambda s: None) as c:
        assert c.get("https://example.invalid/x").status_code == 403
    assert calls["n"] == 1


def test_client_waits_at_least_one_second_between_requests_to_a_host():
    waits: list[float] = []
    now = {"t": 100.0}
    with PoliteClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"x")),
        sleep=waits.append,
        clock=lambda: now["t"],
    ) as c:
        c.get("https://a.example.invalid/1")
        now["t"] += 0.25
        c.get("https://a.example.invalid/2")
        c.get("https://b.example.invalid/1")  # a different host does not wait
    assert waits == [pytest.approx(0.75)]


def test_user_agent_is_built_from_site_config():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["ua"] = request.headers["user-agent"]
        return httpx.Response(200, content=b"x")

    with PoliteClient(transport=httpx.MockTransport(handler), sleep=lambda s: None) as c:
        c.get("https://example.invalid/")
    site = settings.load_yaml("site")["site"]
    assert seen["ua"] == f"BillOdds/1.0 (+{site['url']}; {site['contact_email']})"


# --- Encoding and parsing -----------------------------------------------------------------------


def test_cp1252_file_with_curly_quotes_decodes_correctly():
    text, encoding = decode((FIX / "lis" / "bills_cp1252.csv").read_bytes())
    assert encoding == "cp1252"
    assert "\u201cshort\u201d" in text
    assert "patron\u2019s" in text
    assert "Ca\u00f1on" in text


def test_utf8_bom_is_removed_and_header_quotes_and_spaces_are_stripped():
    raw = '\ufeff"HST_BILNO", "HST_REFID", "HST_URL"\n"HB1","HB1F1","u"\n'.encode()
    parsed = parse_csv(raw)
    assert parsed.encoding == "utf-8-sig"
    assert parsed.header == ["HST_BILNO", "HST_REFID", "HST_URL"]


def test_sponsors_quote_defect_is_repaired_and_counted():
    raw = (FIX / "lis" / "blob_Sponsors_defect.csv").read_bytes()
    parsed = parse_csv(raw, repairs=["sponsors_patron_type_quote"])
    assert parsed.repairs == {"sponsors_patron_type_quote": 2}
    assert [r[3] for r in parsed.rows] == ["1 - Chief Patron", "2 - Chief Co-Patron"]


def test_sponsors_repair_also_works_with_crlf_line_ends():
    raw = (FIX / "lis" / "blob_Sponsors_defect.csv").read_bytes().replace(b"\n", b"\r\n")
    parsed = parse_csv(raw, repairs=["sponsors_patron_type_quote"])
    assert parsed.repairs == {"sponsors_patron_type_quote": 2}


def test_undocumented_quote_defect_fails_the_parse_instead_of_being_guessed():
    from ingest.fetch import ParseError

    raw = (FIX / "lis" / "blob_Sponsors_defect.csv").read_bytes()
    with pytest.raises(ParseError):
        parse_csv(raw)  # no repair named: the strict parser refuses the file


# --- Contract violations ------------------------------------------------------------------------


def _members_rows(n: int = 80) -> tuple[list[str], list[list[str]]]:
    parsed = parse_csv((FIX / "lis" / "legacy_Members.csv").read_bytes())
    return parsed.header, parsed.rows[:n]


def test_valid_fixture_passes_its_contract():
    header, rows = _members_rows()
    assert (
        check_table(load_contract(Era.LIS_LEGACY, "Members"), header, rows, session_code="20231")
        == []
    )


def test_renamed_column_raises_and_names_old_and_new_column():
    header, rows = _members_rows()
    header = [("MBR_NAME_FULL" if h == "MBR_NAME" else h) for h in header]
    problems = check_table(
        load_contract(Era.LIS_LEGACY, "Members"), header, rows, session_code="20231"
    )
    text = "\n".join(problems)
    assert "MBR_NAME" in text and "MBR_NAME_FULL" in text and "renamed" in text
    err = SchemaContractError("lis_legacy/20231/Members", problems)
    assert "MBR_NAME_FULL" in str(err)
    assert err.exit_code == 2


def test_columns_match_regardless_of_order_and_case():
    header, rows = _members_rows()
    order = [2, 0, 3, 1]
    header2 = [header[i].lower() for i in order]
    rows2 = [[r[i] for i in order] for r in rows]
    assert (
        check_table(load_contract(Era.LIS_LEGACY, "Members"), header2, rows2, session_code="20231")
        == []
    )


def test_duplicate_primary_key_lists_the_duplicates():
    header, rows = _members_rows()
    rows = rows + [rows[0], rows[1]]
    problems = check_table(
        load_contract(Era.LIS_LEGACY, "Members"), header, rows, session_code="20231"
    )
    dup = [p for p in problems if "primary key" in p]
    assert dup and "H0001" in dup[0] and "H0002" in dup[0] and "2 duplicated" in dup[0]


def test_row_count_collapse_raises_for_the_live_session():
    contract = load_contract(Era.LIS_BLOB, "Bills")
    header = [c.name for c in contract.columns]
    flags = set(contract.accepted_values)
    row = [
        "N" if c.name in flags else ("1/13/2027" if c.type == "date" else "x")
        for c in contract.columns
    ]
    rows = [[f"HB{i}"] + row[1:] for i in range(1, 41)]
    problems = check_table(contract, header, rows, session_code="20271", previous_rows=2500)
    assert any("fell from 2500 to 40" in p for p in problems)


def test_row_count_below_minimum_raises_for_a_closed_session():
    header, rows = _members_rows(40)  # the contract requires at least 70 for a regular session
    problems = check_table(
        load_contract(Era.LIS_LEGACY, "Members"), header, rows, session_code="20231"
    )
    assert any("below the minimum 70" in p for p in problems)


def test_date_in_the_wrong_era_format_fails():
    contract = load_contract(Era.LIS_BLOB, "Docket")
    header = [c.name for c in contract.columns]
    rows = [["S01", f"2026-01-{d:02d}", "1", f"SB{d}"] for d in range(1, 10)]
    problems = check_table(contract, header, rows, session_code="20271")
    assert any("Doc_date" in p and "%m/%d/%Y" in p for p in problems)


def test_null_in_non_nullable_column_and_bad_flag_value_fail():
    header, rows = _members_rows()
    rows[3] = [rows[3][0], "", rows[3][2], rows[3][3]]
    rows[4] = ["X"] + rows[4][1:]
    problems = check_table(
        load_contract(Era.LIS_LEGACY, "Members"), header, rows, session_code="20231"
    )
    assert any("MBR_MBRNO" in p and "null" in p for p in problems)
    assert any("MBR_HOU" in p and "'X'" in p for p in problems)


def test_only_validated_files_reach_the_validated_folder(isolated_data):
    server = FakeServer()
    src = _source()
    body = (FIX / "lis" / "legacy_Members.csv").read_bytes()
    server.put(src.url, body.replace(b"MBR_NAME", b"MBR_FULLNAME"), '"bad"')
    with server.client() as client:
        r = fetch_file(client, src)
    rel = r.manifest_entry["archive_path"]
    with pytest.raises(SchemaContractError):
        validate_file(era=src.era, session_code="20231", file="Members", archive_rel=rel)
    assert not (isolated_data / "raw" / "validated" / rel).exists()

    from ingest.to_parquet import write_lis_bronze

    with pytest.raises(FileNotFoundError, match="has not passed validation"):
        write_lis_bronze(src.era, "20231", "Members", rel)


# --- Idempotency --------------------------------------------------------------------------------


def _serve_legacy_fixtures(server: FakeServer) -> None:
    for file, fixture in (
        ("Members", "legacy_Members.csv"),
        ("Committees", "legacy_Committees.csv"),
    ):
        server.put(_source("20231", file).url, (FIX / "lis" / fixture).read_bytes(), f'"{file}"')


def _bronze_bytes(root: Path) -> dict[str, bytes]:
    base = root / "warehouse" / "bronze"
    return {str(p.relative_to(base)): p.read_bytes() for p in sorted(base.rglob("*.parquet"))}


def test_backfill_twice_produces_byte_identical_bronze(isolated_data):
    from ingest.run import process_lis

    server = FakeServer()
    _serve_legacy_fixtures(server)
    with server.client() as client:
        assert (
            process_lis(
                client,
                "20231",
                ["Members", "Committees"],
                backfill=True,
                force=False,
                dry_run=False,
            ).exit_code
            == 0
        )
        first = _bronze_bytes(isolated_data)
        n_requests = len(server.requests)
        assert (
            process_lis(
                client,
                "20231",
                ["Members", "Committees"],
                backfill=True,
                force=False,
                dry_run=False,
            ).exit_code
            == 0
        )
        # Closed sessions are fetched once: the second backfill sends no request at all.
        assert len(server.requests) == n_requests
        # Rebuilding bronze from the same validated files gives the same bytes.
        assert (
            process_lis(
                client, "20231", ["Members", "Committees"], backfill=True, force=True, dry_run=False
            ).exit_code
            == 0
        )
    second = _bronze_bytes(isolated_data)
    assert set(first) == {
        "members/session_code=20231/"
        + next(iter(k.split("/")[-1] for k in first if k.startswith("members"))),
        "committees/session_code=20231/"
        + next(iter(k.split("/")[-1] for k in first if k.startswith("committees"))),
    }
    assert first == second


def test_bronze_keeps_values_renames_columns_and_adds_provenance(isolated_data):
    import pyarrow.parquet as pq

    from ingest.run import process_lis

    server = FakeServer()
    _serve_legacy_fixtures(server)
    with server.client() as client:
        process_lis(client, "20231", ["Members"], backfill=True, force=False, dry_run=False)
    part = next((isolated_data / "warehouse" / "bronze" / "members").rglob("*.parquet"))
    t = pq.read_table(part).to_pylist()
    assert len(t) == 80
    first = t[0]
    assert first["mbr_name"] == "Example, Member 001".ljust(30)  # padding kept
    assert first["file_row_number"] == 1
    assert first["session_code"] == "20231" and first["source_era"] == "lis_legacy"
    assert first["source_url"].endswith("/231/Members.csv")
    assert len(first["source_sha256"]) == 64 and first["fetched_at_utc"] is not None


# --- LegiScan -----------------------------------------------------------------------------------


def _dataset_zip(bills=("bill_HB1.json", "bill_SB2.json"), drop_field: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        folder = "VA/2027-2027_Regular_Session"
        for name in bills:
            obj = json.loads((FIX / "legiscan" / name).read_text())
            if drop_field:
                obj["bill"].pop(drop_field)
            zf.writestr(f"{folder}/bill/{name.removeprefix('bill_')}", json.dumps(obj))
        for name in ("person_1.json", "person_2.json"):
            obj = json.loads((FIX / "legiscan" / name).read_text())
            zf.writestr(f"{folder}/people/{obj['person']['people_id']}.json", json.dumps(obj))
        obj = json.loads((FIX / "legiscan" / "roll_call_501.json").read_text())
        zf.writestr(f"{folder}/vote/501.json", json.dumps(obj))
    return buf.getvalue()


class FakeLegiScan:
    def __init__(self, zip_bytes: bytes, fail_download: bool = False) -> None:
        import base64

        self.listing = json.loads((FIX / "legiscan" / "dataset_list.json").read_text())
        self.zip_b64 = base64.b64encode(zip_bytes).decode()
        self.fail_download = fail_download
        self.ops: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        op = request.url.params.get("op")
        self.ops.append(op)
        if op == "getDatasetList":
            return httpx.Response(200, json=self.listing)
        if op == "getDataset":
            if self.fail_download:
                return httpx.Response(500)
            return httpx.Response(200, json={"status": "OK", "dataset": {"zip": self.zip_b64}})
        return httpx.Response(400)

    def client(self) -> PoliteClient:
        return PoliteClient(transport=httpx.MockTransport(self.handler), sleep=lambda s: None)


def test_legiscan_unchanged_dataset_hash_downloads_nothing():
    from ingest.legiscan import fetch_sessions

    fake = FakeLegiScan(_dataset_zip())
    with fake.client() as c:
        first = fetch_sessions(c, ["20271"])
        second = fetch_sessions(c, ["20271"])
    assert first[0].downloaded and not second[0].downloaded
    assert fake.ops == ["getDatasetList", "getDataset", "getDatasetList"]
    assert [e["changed"] for e in read_manifest()] == [True, False]


def test_legiscan_key_never_appears_in_manifest_logs_or_errors(isolated_data, caplog):
    from ingest.legiscan import fetch_sessions

    caplog.set_level(logging.DEBUG)
    fake = FakeLegiScan(_dataset_zip())
    with fake.client() as c:
        fetch_sessions(c, ["20271"])
    fail = FakeLegiScan(_dataset_zip(), fail_download=True)
    with fail.client() as c, pytest.raises(FetchError) as excinfo:
        fetch_sessions(c, ["20271"], force=True)

    written = "".join(
        p.read_text(errors="replace")
        for p in isolated_data.rglob("*")
        if p.is_file() and p.suffix in (".jsonl", ".json")
    )
    logs = "\n".join(r.getMessage() for r in caplog.records)
    assert FAKE_KEY not in written
    assert FAKE_KEY not in logs
    assert FAKE_KEY not in str(excinfo.value)
    assert "key=REDACTED" in logs  # the httpx request line was logged, redacted
    assert "ACCESSKEYEXAMPLE0001" not in logs  # the per-dataset access key is redacted too


def test_legiscan_session_mapping_fails_on_unknown_or_duplicate_session():
    listing = json.loads((FIX / "legiscan" / "dataset_list.json").read_text())["datasetlist"]
    ok = match_legiscan_sessions(
        listing, [LegiScanSession("20212", 2021, True, r"^2021 Special I$", "training")]
    )
    assert ok["20212"]["session_id"] == 9002  # "Special II" does not match "Special I"

    with pytest.raises(SessionMappingError, match="no dataset matches"):
        match_legiscan_sessions(
            listing, [LegiScanSession("20191", 2019, False, r"^2019 Regular Session$", "t")]
        )
    with pytest.raises(SessionMappingError, match="ambiguous"):
        match_legiscan_sessions(
            listing, [LegiScanSession("20212", 2021, True, r"^2021 Special", "t")]
        )
    with pytest.raises(SessionMappingError, match="listed twice"):
        s = LegiScanSession("20211", 2021, False, r"^2021 Regular Session$", "t")
        match_legiscan_sessions(listing, [s, s])


def test_legiscan_missing_field_raises_schema_contract_error(isolated_data):
    from ingest.fetch import write_once

    rel = "legiscan/20271/20261217T000000Z__aaaaaaaaaaaa.zip"
    write_once(isolated_data / "raw" / rel, _dataset_zip(drop_field="bill_number"))
    with pytest.raises(SchemaContractError, match="missing field 'bill_number'"):
        validate_legiscan_dataset(session_code="20271", archive_rel=rel)


def test_legiscan_dataset_flattens_to_bronze_tables_with_parent_ids(isolated_data):
    import pyarrow.parquet as pq

    from ingest.legiscan import fetch_sessions
    from ingest.to_parquet import LEGISCAN_TABLES, write_legiscan_bronze

    fake = FakeLegiScan(_dataset_zip())
    with fake.client() as c:
        r = fetch_sessions(c, ["20271"])[0]
    rel = r.archive_path.relative_to(isolated_data / "raw").as_posix()
    validate_legiscan_dataset(session_code="20271", archive_rel=rel)
    counts = write_legiscan_bronze("20271", rel, tables=LEGISCAN_TABLES)
    assert counts == {
        "legiscan_bills": 2,
        "legiscan_history": 4,
        "legiscan_sponsors": 2,
        "legiscan_texts": 2,
        "legiscan_roll_calls": 1,
        "legiscan_votes": 2,
        "legiscan_people": 2,
    }
    hist = pq.read_table(
        next((isolated_data / "warehouse" / "bronze" / "legiscan_history").rglob("*.parquet"))
    )
    rows = hist.to_pylist()
    assert [(x["bill_number"], x["history_position"]) for x in rows] == [
        ("HB1", 1),
        ("HB1", 2),
        ("SB2", 1),
        ("SB2", 2),
    ]
    assert all(
        x["source_url"].startswith("https://api.legiscan.com/") and "key=" not in x["source_url"]
        for x in rows
    )


# --- Network smoke test (skipped by default) -----------------------------------------------------


@pytest.mark.network
def test_live_2027_bills_file_answers_a_head_request():
    src = _source("20271", "Bills")
    resp = httpx.head(src.url, headers={"User-Agent": settings.user_agent()}, timeout=30)
    assert resp.status_code == 200


def test_legacy_vote_statements_dates_are_iso_not_the_legacy_era_format():
    # Found by the backfill: legacy VoteStatements writes Vote_Date as 2023-02-22 while every
    # other legacy date is MM/DD/YY. The contract carries a file-level ISO date format.
    contract = load_contract(Era.LIS_LEGACY, "VoteStatements")
    header = [c.name for c in contract.columns]
    rows = [[f"HB{i}", "H0101V0001", "2023-02-22", "x", "x", "Example statement"] for i in range(8)]
    assert check_table(contract, header, rows, session_code="20231") == []
    rows[0][2] = "02/22/23"
    assert any("Vote_Date" in p for p in check_table(contract, header, rows, session_code="20231"))


# --- Live versions in bronze (D-34.4) ------------------------------------------------------


class Clock:
    """A fake UTC clock that moves one hour per call, so every fetch gets its own stamp."""

    def __init__(self) -> None:
        from datetime import UTC, datetime

        self.t = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

    def __call__(self):
        from datetime import timedelta

        self.t += timedelta(hours=1)
        return self.t


def _sponsors(extra_rows: int = 0, duplicate: bool = False) -> bytes:
    """A blob Sponsors file (with the real quoting defect) plus optional extra or duplicate rows."""
    body = (FIX / "lis" / "blob_Sponsors_defect.csv").read_bytes()
    for i in range(extra_rows):
        body += f'"Example Member X{i}","H01{i:02d}","HB9",'.encode() + b'"1" - Chief Patron\n'
    if duplicate:
        body += b'"Example Member One","H0001","HB1","1" - Chief Patron\n'
    return body


def _blob_members(n: int) -> bytes:
    lines = ['"MBR_HOU","MBR_MBRNO","MBR_NAME"']
    lines += [f'"H","H{i:04d}","Example, Member {i:03d}"' for i in range(1, n + 1)]
    return ("\ufeff" + "\n".join(lines) + "\n").encode()


def _parts(root: Path, table: str, session: str = "20271") -> list[Path]:
    return sorted((root / "warehouse" / "bronze" / table / f"session_code={session}").glob("*"))


def test_live_versioned_file_keeps_every_version_even_after_a_revert(isolated_data, monkeypatch):
    import pyarrow.parquet as pq

    from ingest.run import process_lis

    monkeypatch.setattr("ingest.fetch.utc_now", Clock())
    server = FakeServer()
    url = _source("20271", "Sponsors").url
    # v2 corrects a name; v3 reverts it, so its bytes equal v1's (row counts stay the same, as
    # the live shrink check requires).
    v1 = _sponsors()
    versions = [v1, v1.replace(b"Member Two", b"Member 2"), v1]
    with server.client() as client:
        for i, body in enumerate(versions):
            server.put(url, body, f'"v{i}"')
            assert process_lis(client, "20271", ["Sponsors"]).exit_code == 0
    parts = _parts(isolated_data, "sponsors")
    assert len(parts) == 3  # the revert is its own version, with its own fetch time
    stamps = [pq.read_table(p).column("fetched_at_utc")[0].as_py() for p in parts]
    rows = [pq.read_table(p).num_rows for p in parts]
    assert stamps == sorted(set(stamps)) and rows == [2, 2, 2]


def test_live_file_outside_the_versioned_list_keeps_only_the_newest(isolated_data, monkeypatch):
    from ingest.run import process_lis

    monkeypatch.setattr("ingest.fetch.utc_now", Clock())
    server = FakeServer()
    url = _source("20271", "Members").url
    with server.client() as client:
        for i, n in enumerate((140, 141)):
            server.put(url, _blob_members(n), f'"v{i}"')
            assert process_lis(client, "20271", ["Members"]).exit_code == 0
    parts = _parts(isolated_data, "members")
    assert len(parts) == 1 and parts[0].name.endswith(".parquet")
    assert len(_archived_files(isolated_data)) == 2  # the raw archive still keeps both


def test_superseded_invalid_version_fails_until_replaced_then_is_skipped(
    isolated_data, monkeypatch, caplog
):
    from ingest.run import process_lis

    monkeypatch.setattr("ingest.fetch.utc_now", Clock())
    server = FakeServer()
    url = _source("20271", "Sponsors").url
    with server.client() as client:
        server.put(url, _sponsors(), '"good1"')
        assert process_lis(client, "20271", ["Sponsors"]).exit_code == 0
        server.put(url, _sponsors(duplicate=True), '"bad"')
        bad = process_lis(client, "20271", ["Sponsors"])
        assert bad.exit_code == 2 and bad.outcomes["20271/Sponsors"] == "contract_failed"
        # Still the newest version an hour later (304): the run keeps failing loudly.
        assert process_lis(client, "20271", ["Sponsors"]).exit_code == 2
        server.put(url, _sponsors(extra_rows=1), '"good2"')
        caplog.set_level(logging.INFO)
        assert process_lis(client, "20271", ["Sponsors"]).exit_code == 0
        assert "superseded_invalid_versions" in caplog.text
        assert len(_parts(isolated_data, "sponsors")) == 2  # the two valid versions only
        # A forced refetch or an offline rebuild must not re-fail the superseded bad hour.
        assert process_lis(client, "20271", ["Sponsors"], force=True).exit_code == 0
        assert process_lis(client, "20271", ["Sponsors"], rebuild_bronze=True).exit_code == 0
    assert len(_parts(isolated_data, "sponsors")) == 2


def test_rebuild_keeps_the_last_good_part_when_the_newest_version_is_invalid(isolated_data):
    from ingest.run import process_lis

    server = FakeServer()
    url = _source("20231", "Members").url
    good = (FIX / "lis" / "legacy_Members.csv").read_bytes()
    with server.client() as client:
        server.put(url, good, '"good"')
        assert process_lis(client, "20231", ["Members"]).exit_code == 0
        before = _parts(isolated_data, "members", "20231")
        server.put(url, good.replace(b"MBR_NAME", b"MBR_FULLNAME"), '"bad"')
        assert process_lis(client, "20231", ["Members"]).exit_code == 2
        assert process_lis(client, "20231", ["Members"], rebuild_bronze=True).exit_code == 2
    assert _parts(isolated_data, "members", "20231") == before  # last good part still there


def test_live_row_count_collapse_fails_the_run_end_to_end(isolated_data, monkeypatch):
    from ingest.run import process_lis

    monkeypatch.setattr("ingest.fetch.utc_now", Clock())
    server = FakeServer()
    url = _source("20271", "Sponsors").url
    with server.client() as client:
        server.put(url, _sponsors(extra_rows=2498), '"full"')  # 2 + 2,498 = 2,500 rows
        assert process_lis(client, "20271", ["Sponsors"]).exit_code == 0
        server.put(url, _sponsors(extra_rows=38), '"collapsed"')  # 40 rows
        report = process_lis(client, "20271", ["Sponsors"])
    assert report.exit_code == 2 and report.outcomes["20271/Sponsors"] == "contract_failed"
    log = (isolated_data / "raw" / "validated" / "_validation.jsonl").read_text()
    assert "row count fell from 2500 to 40" in log
    assert len(_parts(isolated_data, "sponsors")) == 1  # the collapsed version is not loaded


def test_validate_file_raises_and_lists_duplicate_keys(isolated_data):
    from ingest.fetch import write_once

    rel = "lis/20271/Sponsors/20261217T000000Z__aaaaaaaaaaaa.csv"
    write_once(isolated_data / "raw" / rel, _sponsors(duplicate=True))
    with pytest.raises(SchemaContractError, match="HB1/H0001/1 - Chief Patron") as exc:
        validate_file(era=Era.LIS_BLOB, session_code="20271", file="Sponsors", archive_rel=rel)
    assert exc.value.exit_code == 2


def test_2027_versions_survive_when_the_live_session_moves_on(isolated_data, monkeypatch):
    from ingest.run import process_lis

    monkeypatch.setattr("ingest.fetch.utc_now", Clock())
    server = FakeServer()
    url = _source("20271", "Sponsors").url
    v1 = _sponsors()
    with server.client() as client:
        server.put(url, v1, '"a"')
        process_lis(client, "20271", ["Sponsors"])
        monkeypatch.setattr("ingest.sources.live_session", lambda: "20281")
        server.put(url, v1.replace(b"Member Two", b"Member 2"), '"b"')
        assert process_lis(client, "20271", ["Sponsors"]).exit_code == 0
    assert len(_parts(isolated_data, "sponsors")) == 2


def test_legiscan_session_mapping_failure_exits_2_not_a_traceback(isolated_data):
    from ingest.run import main

    fake = FakeLegiScan(_dataset_zip())  # its list has no 2019 session
    assert main(["--legiscan-sessions", "20191"], client_factory=fake.client) == 2
    assert fake.ops == ["getDatasetList"]


def test_rebuild_bronze_sends_no_request_and_gives_identical_bytes(isolated_data):
    from ingest.run import main

    server = FakeServer()
    _serve_legacy_fixtures(server)
    args = ["--sessions", "20231", "--files", "Members,Committees"]
    assert main(args, client_factory=server.client) == 0
    before, n = _bronze_bytes(isolated_data), len(server.requests)
    assert main([*args, "--rebuild-bronze"], client_factory=server.client) == 0
    assert len(server.requests) == n
    assert _bronze_bytes(isolated_data) == before


# --- Command line (D-34.6) -----------------------------------------------------------------


def test_cli_exit_code_is_3_on_fetch_failure_and_2_on_contract_failure(isolated_data):
    from ingest.run import main

    server = FakeServer()  # serves nothing: every GET is a 404
    assert main(["--sessions", "20231", "--files", "Members"], client_factory=server.client) == 3

    server.put(
        _source("20231", "Members").url,
        (FIX / "lis" / "legacy_Members.csv").read_bytes().replace(b"MBR_NAME", b"MBR_FULL"),
        '"x"',
    )
    assert main(["--sessions", "20231", "--files", "Members"], client_factory=server.client) == 2


def test_cli_dry_run_sends_no_request_and_writes_nothing(isolated_data):
    from ingest.run import main

    def no_client():
        raise AssertionError("a dry run must not open a client")

    assert main(["--live", "--dry-run"], client_factory=no_client) == 0
    assert not (isolated_data / "raw" / "_manifest.jsonl").exists()


def test_cli_rejects_a_session_or_file_outside_the_registry(isolated_data):
    from ingest.run import main

    for argv in (["--sessions", "20221"], ["--sessions", "20231", "--files", "Bogus"]):
        with pytest.raises(SystemExit) as exc:
            main(argv)
        assert exc.value.code == 2  # argparse usage error


def test_cli_waits_for_the_lock_and_gives_up_with_exit_3(isolated_data):
    from ingest.run import main, run_lock

    with run_lock(timeout=0):
        assert main(["--live", "--lock-timeout", "0"], client_factory=FakeServer().client) == 3


# --- Guard against publishing raw data (D-34.7) --------------------------------------------


def _load_script(name: str):
    """Import scripts/<name>.py (scripts/ is not a package). Registering the module in
    sys.modules first is what lets the dataclasses inside it resolve their own module."""
    import importlib.util
    import sys

    path = settings.REPO_ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _guard():
    return _load_script("check_no_raw_data")


def _scratch_repo(root: Path) -> Path:
    """A throwaway git repository with our contracts, so the guard can recognise LIS headers."""
    import shutil
    import subprocess

    repo = root / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    shutil.copytree(settings.CONTRACTS_DIR, repo / "ingest" / "contracts")
    return repo


def _stage(repo: Path, files: dict[str, bytes]) -> None:
    import subprocess

    for rel, data in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_bytes(data)
    subprocess.run(["git", "-C", str(repo), "add", *files], check=True)


def test_guard_catches_a_staged_lis_csv_and_a_staged_legiscan_zip(tmp_path, capsys):
    guard = _guard()
    repo = _scratch_repo(tmp_path)
    vote_lines = b'"H0101V0001","H0001","Y","H0002","N"\n"H0101V0002","H0001","Y"\n'
    _stage(
        repo,
        {
            "exports/members.csv": _blob_members(3),
            "exports/VA_2027.zip": _dataset_zip(),
            "exports/votes.csv": vote_lines,
            "exports/person.json": (FIX / "legiscan" / "person_1.json").read_bytes(),
            "data/raw/notes.txt": b"anything at all",
            "docs/derived.csv": b"session_code,bills\n20271,505\n",  # derived data is fine
        },
    )
    problems = guard.find_problems(repo)
    flagged = sorted(p.split(":")[0] for p in problems)
    assert flagged == [
        "data/raw/notes.txt",
        "exports/VA_2027.zip",
        "exports/members.csv",
        "exports/person.json",
        "exports/votes.csv",
    ]
    assert any("lis_blob/Members" in p for p in problems)
    assert guard.main(["--repo", str(repo)]) == 1
    assert "refusing to commit" in capsys.readouterr().err


def test_guard_recognises_vote_files_of_every_era_and_renamed_exports(tmp_path):
    import os

    guard = _guard()
    repo = _scratch_repo(tmp_path)
    # Invented votes in the real id formats: blob House floor (8 digits) with the stray first
    # line, Senate floor, blob 2025 (7 digits), legacy committee; and a 2027-style id-only file.
    blob = b'"10458X"\n"26110000","H0206","X","H0172","Y"\n"SV901","S0001","N"\n'
    legacy = b'"H0101C0005"\n"H14V0011","H0247","Y","H0136","A"\n"2510002","H0172","Y"\n'
    _stage(
        repo,
        {
            "a/vote_blob.csv": blob,
            "a/vote_legacy.csv": legacy,
            "a/vote_2027.txt": b'"SV1X"\n"SV2X"\n',  # renamed: the extension does not matter
            "a/members_export.txt": _blob_members(3),
            "a/notes.txt": b"HB1 passed\nSB2 failed\n",  # prose is fine
        },
    )
    # Staged, then deleted from the working tree: the staged copy is what would be committed.
    os.remove(repo / "a" / "vote_blob.csv")
    flagged = sorted(p.split(":")[0] for p in guard.find_problems(repo))
    assert flagged == [
        "a/members_export.txt",
        "a/vote_2027.txt",
        "a/vote_blob.csv",
        "a/vote_legacy.csv",
    ]


def test_guard_allows_reproducible_fixtures_but_not_an_edited_copy(tmp_path):
    import shutil

    guard = _guard()
    repo = _scratch_repo(tmp_path)
    fixtures = repo / "tests" / "fixtures"
    fixtures.mkdir(parents=True)
    shutil.copy(FIX / "make_fixtures.py", fixtures / "make_fixtures.py")
    staged: dict[str, bytes] = {}
    for p in sorted(FIX.rglob("*")):
        if p.is_file() and p.suffix in (".csv", ".json", ".py"):
            staged[(Path("tests/fixtures") / p.relative_to(FIX)).as_posix()] = p.read_bytes()
    _stage(repo, staged)
    assert guard.find_problems(repo) == []

    edited = staged["tests/fixtures/lis/legacy_Members.csv"].replace(b"Member 001", b"Member 999")
    _stage(repo, {"tests/fixtures/lis/legacy_Members.csv": edited})
    (problem,) = guard.find_problems(repo)
    assert problem.startswith("tests/fixtures/lis/legacy_Members.csv")
    assert "not reproduced by make_fixtures.py" in problem


def test_guard_finds_the_api_key_and_files_excluded_on_this_machine(tmp_path):
    guard = _guard()
    repo = _scratch_repo(tmp_path)
    _stage(repo, {"notes.md": f"key is {FAKE_KEY}\n".encode(), "private.md": b"plans\n"})
    (repo / ".git" / "info" / "exclude").write_text("private.md\n")
    problems = guard.find_problems(repo, api_key=FAKE_KEY)
    assert problems == [
        "notes.md: contains the value of LEGISCAN_API_KEY",
        "private.md: tracked, but .git/info/exclude keeps it on this machine only",
    ]
    assert all(FAKE_KEY not in p for p in problems)  # the key itself is never printed


def test_this_repository_passes_the_guard():
    # No key: this test file contains FAKE_KEY on purpose (and the real key is checked by the
    # pre-commit hook, which runs in the owner's shell where LEGISCAN_API_KEY is set).
    assert _guard().find_problems(settings.REPO_ROOT, api_key=None) == []


# --- Data dictionary (D-34.8) --------------------------------------------------------------


def _gen_dictionary():
    return _load_script("gen_data_dictionary")


def test_committed_data_dictionary_is_up_to_date():
    gen = _gen_dictionary()
    committed = (settings.REPO_ROOT / "docs" / "DATA_DICTIONARY.md").read_text(encoding="utf-8")
    assert gen.render() == committed, "run: uv run python scripts/gen_data_dictionary.py"
    assert gen.render() == gen.render()  # idempotent: no timestamps, fixed order


def test_data_dictionary_documents_every_column_the_bronze_writer_produces(isolated_data):
    import pyarrow.parquet as pq

    from ingest.legiscan import fetch_sessions
    from ingest.run import process_lis
    from ingest.to_parquet import PROVENANCE, write_legiscan_bronze

    gen = _gen_dictionary()
    documented = {t: {c.name for c in cols} for t, cols in gen.legiscan_columns().items()}
    documented |= {
        t: {c.name for c in gen.lis_columns(cs)} for t, cs in gen.lis_contracts().items()
    }

    server = FakeServer()
    _serve_legacy_fixtures(server)
    with server.client() as client:
        process_lis(client, "20231", ["Members", "Committees"], backfill=True)
    with FakeLegiScan(_dataset_zip()).client() as c:
        r = fetch_sessions(c, ["20271"])[0]
    rel = r.archive_path.relative_to(isolated_data / "raw").as_posix()
    validate_legiscan_dataset(session_code="20271", archive_rel=rel)
    write_legiscan_bronze("20271", rel)

    bronze = isolated_data / "warehouse" / "bronze"
    for table_dir in sorted(bronze.iterdir()):
        part = next(table_dir.rglob("*.parquet"))
        built = set(pq.read_schema(part).names) - set(PROVENANCE)
        assert built <= documented[table_dir.name], (
            table_dir.name,
            built - documented[table_dir.name],
        )


def test_data_dictionary_fails_on_a_column_without_a_description():
    gen = _gen_dictionary()
    cols = [gen.Col("bill_id", "string", False, {"lis_blob"}), gen.Col("new_col", "string", True)]
    desc = {"columns": {"bill_id": "Bill number."}}
    with pytest.raises(gen.MissingDescription, match="new_col"):
        gen._describe("bills", cols, desc, common={})
    with pytest.raises(gen.MissingDescription, match="unknown columns"):
        gen._describe("bills", cols[:1], {"columns": {"bill_id": "x", "gone": "y"}}, common={})
