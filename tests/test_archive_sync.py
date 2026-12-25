"""The archive sync with the private bucket and the deploy gate (D-52).

Both run against an in-memory bucket (`MemoryStore`), so nothing here touches the network, and
every test writes into its own temporary data folder (BILLODDS_DATA_DIR).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json

import pytest

from ingest import archive_sync as sync
from model import deploy_gate as gate


class MemoryStore:
    """A bucket in a dict, with R2's write-once conditional PUT."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.gets = 0

    def list_keys(self) -> set[str]:
        return set(self.objects)

    def get(self, key: str) -> bytes:
        self.gets += 1
        return self.objects[key]

    def put_new(self, key: str, data: bytes) -> bool:
        if key in self.objects:
            return False
        self.objects[key] = data
        return True


@pytest.fixture
def raw(tmp_path, monkeypatch):
    monkeypatch.setenv("BILLODDS_DATA_DIR", str(tmp_path / "data"))
    path = tmp_path / "data" / "raw"
    path.mkdir(parents=True)
    return path


def archive(raw, file: str, stamp: str, body: bytes, *, session: str = "20271") -> str:
    """Archive one version as ingest.fetch does: the file plus a canonical manifest line."""
    sha = hashlib.sha256(body).hexdigest()
    rel = f"lis/{session}/{file}/{stamp}__{sha[:12]}.csv"
    (raw / rel).parent.mkdir(parents=True, exist_ok=True)
    (raw / rel).write_bytes(body)
    when = dt.datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").strftime("%Y-%m-%dT%H:%M:%SZ")
    entry = {"archive_path": rel, "changed": True, "fetched_at_utc": when, "file": file,
             "session_code": session, "sha256": sha, "status": 200, "url": f"u/{file}"}  # fmt: skip
    with (raw / "_manifest.jsonl").open("a") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")
    return rel


def unchanged(raw, file: str, when: str) -> None:
    """A 304 line: no new file."""
    entry = {"archive_path": None, "changed": False, "fetched_at_utc": when, "file": file,
             "session_code": "20271", "status": 304, "url": f"u/{file}"}  # fmt: skip
    with (raw / "_manifest.jsonl").open("a") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


def test_push_then_pull_rebuilds_an_identical_archive_on_an_empty_machine(raw, tmp_path):
    a = archive(raw, "Bills", "20261218T004425Z", b"bills v1\n")
    b = archive(raw, "History", "20261218T004426Z", b"history v1\n")
    unchanged(raw, "Bills", "2026-12-18T01:07:00Z")
    store = MemoryStore()
    pushed = sync.push(store, raw)
    assert (pushed.files, pushed.segments) == (2, 1)

    empty = tmp_path / "ci" / "raw"
    empty.mkdir(parents=True)
    pulled = sync.pull(store, empty)
    assert pulled.files == 2
    assert (empty / "_manifest.jsonl").read_bytes() == (raw / "_manifest.jsonl").read_bytes()
    assert (empty / a).read_bytes() == b"bills v1\n" and (empty / b).exists()


def test_two_writers_merge_without_overwriting_and_keep_time_order(raw, tmp_path):
    archive(raw, "Bills", "20261218T004425Z", b"v1\n")
    store = MemoryStore()
    sync.push(store, raw)

    # A second machine pulls, archives a newer version, pushes; meanwhile the first one
    # records an hour of 304s. Neither push may replace the other's lines.
    ci = tmp_path / "ci" / "raw"
    ci.mkdir(parents=True)
    sync.pull(store, ci)
    newer = archive(ci, "Bills", "20261218T112300Z", b"v2\n")
    sync.push(store, ci)
    unchanged(raw, "Bills", "2026-12-18T01:07:00Z")
    sync.push(store, raw)

    assert all(store.put_new(k, b"x") is False for k in list(store.objects))  # write-once
    sync.pull(store, raw)
    lines = (raw / "_manifest.jsonl").read_text().splitlines()
    times = [json.loads(x)["fetched_at_utc"] for x in lines]
    assert len(times) == 3 and times == sorted(times)
    assert (raw / newer).read_bytes() == b"v2\n"
    # The newest Bills version is the CI one, so the Mac's next conditional GET uses it.
    from ingest.fetch import last_entry

    assert last_entry("u/Bills", changed_only=True)["archive_path"] == newer


def test_pull_downloads_each_segment_only_once(raw, tmp_path):
    archive(raw, "Bills", "20261218T004425Z", b"v1\n")
    store = MemoryStore()
    sync.push(store, raw)
    ci = tmp_path / "ci" / "raw"
    ci.mkdir(parents=True)
    sync.pull(store, ci)
    gets = store.gets
    again = sync.pull(store, ci)
    assert (again.files, again.segments, again.lines_added, store.gets) == (0, 0, 0, gets)


def test_pull_fails_loud_on_a_corrupt_bucket_file(raw, tmp_path):
    rel = archive(raw, "Bills", "20261218T004425Z", b"v1\n")
    store = MemoryStore()
    sync.push(store, raw)
    store.objects[rel] = b"tampered\n"
    ci = tmp_path / "ci" / "raw"
    ci.mkdir(parents=True)
    with pytest.raises(sync.IntegrityError, match="SHA-256"):
        sync.pull(store, ci)
    assert not (ci / rel).exists()


def test_pull_fails_loud_when_a_manifest_file_is_missing_everywhere(raw, tmp_path):
    rel = archive(raw, "Bills", "20261218T004425Z", b"v1\n")
    store = MemoryStore()
    sync.push(store, raw)
    del store.objects[rel]
    ci = tmp_path / "ci" / "raw"
    ci.mkdir(parents=True)
    with pytest.raises(sync.IntegrityError, match="not in data/raw/ or the bucket"):
        sync.pull(store, ci)


def test_missing_credentials_name_every_missing_variable():
    with pytest.raises(sync.NotConfiguredError) as err:
        sync.R2Store(env={"R2_BUCKET": "b"})
    for name in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
        assert name in str(err.value)
    assert "R2_BUCKET" not in str(err.value)


def test_fingerprint_changes_with_commit_data_or_eastern_day_and_nothing_else():
    day = dt.date(2026, 12, 21)
    base = gate.fingerprint("abc", {"lis/a.csv": "1", "lis/b.csv": "2"}, day)
    assert base == gate.fingerprint("abc", {"lis/b.csv": "2", "lis/a.csv": "1"}, day)  # order
    assert base != gate.fingerprint("abd", {"lis/a.csv": "1", "lis/b.csv": "2"}, day)
    assert base != gate.fingerprint("abc", {"lis/a.csv": "1", "lis/b.csv": "3"}, day)
    assert base != gate.fingerprint("abc", {"lis/a.csv": "1"}, day)
    next_day = dt.date(2026, 12, 22)
    assert base != gate.fingerprint("abc", {"lis/a.csv": "1", "lis/b.csv": "2"}, next_day)


def test_gate_deploys_once_then_exits_early_until_new_data_arrives(raw, monkeypatch, tmp_path):
    monkeypatch.setenv("GITHUB_SHA", "abc123")
    out = tmp_path / "github_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    archive(raw, "Bills", "20261218T004425Z", b"v1\n")
    store = MemoryStore()

    def decision(*flags: str) -> dict[str, str]:
        out.write_text("")
        assert gate.main(["check", *flags], store=store) == 0
        return dict(line.split("=", 1) for line in out.read_text().split())

    first = decision()
    assert (first["deploy"], first["reason"]) == ("true", "inputs_changed")
    assert gate.main(["mark", "--url", "https://x.vercel.app", "--fingerprint",
                      first["fingerprint"]], store=store) == 0  # fmt: skip
    second = decision()
    assert (second["deploy"], second["reason"]) == ("false", "already_deployed")

    unchanged(raw, "Bills", "2026-12-18T12:07:00Z")  # a 304: still nothing new
    assert decision()["deploy"] == "false"
    archive(raw, "Bills", "20261218T130700Z", b"v2\n")
    assert decision()["deploy"] == "true"

    # --force deploys inputs that were already deployed, and says so.
    third = decision()
    assert gate.main(["mark", "--url", "https://x.vercel.app", "--fingerprint",
                      third["fingerprint"]], store=store) == 0  # fmt: skip
    assert decision()["deploy"] == "false"
    forced = decision("--force")
    assert (forced["deploy"], forced["reason"]) == ("true", "forced")


@pytest.mark.parametrize(
    "url",
    [
        "",
        "http://x.vercel.app",  # not https
        "https://x.vercel.app/path?q=1",
        "https://x.vercel.app\nfingerprint=evil",  # a second line
        "https://x.vercel.app\n",  # a trailing newline (a bare `$` would accept it)
        "https://user@x.vercel.app",
        "Vercel CLI 69.7.0\nhttps://x.vercel.app",  # a noisy capture of the CLI's output
    ],
)
def test_the_deploy_marker_takes_only_a_plain_https_url(raw, url):
    """The URL reaches the record job from the deploy job, which runs npm and Vercel code
    (D-71): anything but one plain https origin is refused and no marker is written."""
    store = MemoryStore()
    assert gate.main(["mark", "--url", url, "--fingerprint", "f" * 64], store=store) == 1
    assert store.objects == {}
    ok = ["mark", "--url", "https://bill-odds-abc123-team.vercel.app", "--fingerprint", "f" * 64]
    assert gate.main(ok, store=store) == 0
    assert gate.marker_key("f" * 64) in store.objects


def test_ci_pull_refuses_to_start_from_an_empty_bucket(raw):
    store = MemoryStore()
    assert sync.main(["pull", "--expect-archive"], store=store) == sync.EXIT_INTEGRITY
    archive(raw, "Bills", "20261218T004425Z", b"v1\n")
    assert sync.main(["push"], store=store) == 0
    assert sync.main(["pull", "--expect-archive"], store=store) == 0


def test_eastern_date_follows_daylight_time():
    """00:30 EDT on July 1 is 04:30 UTC; a fixed UTC-5 offset would still say June 30."""
    from model.publish import eastern_date

    summer = dt.datetime(2027, 7, 1, 4, 30, tzinfo=dt.UTC)
    winter = dt.datetime(2027, 1, 13, 4, 30, tzinfo=dt.UTC)  # 23:30 EST on Jan 12
    assert eastern_date(summer) == dt.date(2027, 7, 1)
    assert eastern_date(winter) == dt.date(2027, 1, 12)


def test_on_session_days_the_heartbeat_forces_a_redeploy_every_few_hours():
    """Same commit, data and day: without a heartbeat one fingerprint all day; with a 4-hour
    heartbeat a new one at 4 AM, 8 AM, ... Eastern, so the site's "Updated" stays honest."""
    from model.deploy_gate import fingerprint

    day = dt.date(2027, 1, 20)
    archive = {"lis/20271/Bills/x.csv": "a" * 64}
    assert fingerprint("c", archive, day) == fingerprint("c", archive, day)
    assert fingerprint("c", archive, day, 2) != fingerprint("c", archive, day, 3)
    assert fingerprint("c", archive, day, None) != fingerprint("c", archive, day, 0)
