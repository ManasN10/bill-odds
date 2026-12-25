"""The audit log (D-09, invariant 5): append-only snapshots chained by hash.

Covers the failure cases the hourly pipeline meets: a retry after a run that stopped halfway,
two runs at once, a tampered or deleted file, and a half-written file left by a crash.
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
import subprocess
from pathlib import Path

import pytest

from pipeline import audit

T0 = dt.datetime(2027, 1, 20, 12, 17, tzinfo=dt.UTC)
META = {"model_version": "v1.0.0", "session_code": "20271", "as_of": "2027-01-19"}


def scores(p: float = 0.4, n: int = 3) -> list[dict]:
    return [
        {
            "bill_key": f"20271:HB{i}",
            "status": "open",
            "current_stage": 0,
            "p_law": p + i / 100,
            "p1": 0.5,
            "p2": 0.6,
            "p3": None,
            "p4": None,
        }
        for i in range(1, n + 1)
    ]


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout


def clone_pair(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A bare 'remote' with an empty audit-log branch and two clones of it."""
    bare = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "audit-log", str(bare))
    seed = tmp_path / "seed"
    git(tmp_path, "clone", "-q", str(bare), str(seed))
    (seed / "README.md").write_text("audit log\n")
    git(seed, "add", "README.md")
    git(seed, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "start")
    git(seed, "push", "-q", "origin", "HEAD:refs/heads/audit-log")
    a, b = tmp_path / "a", tmp_path / "b"
    for c in (a, b):
        git(tmp_path, "clone", "-q", "-b", "audit-log", str(bare), str(c))
    return bare, a, b


def test_first_snapshot_has_no_previous_and_verifies(tmp_path):
    path = audit.write(tmp_path, scores(), META, T0)
    m = json.loads(path.read_text())
    assert m["previous_manifest_sha256"] is None and m["n_rows"] == 3 and m["n_forecasts"] == 3
    assert audit.verify(tmp_path) == 1
    rows = audit.read_snapshot(tmp_path, m)
    assert [r["p_law"] for r in rows] == ["0.410000", "0.420000", "0.430000"]


def test_unchanged_forecasts_add_nothing_so_a_retry_is_safe(tmp_path):
    """A run that pushed its snapshot and then failed to deploy is retried: the same forecasts
    give no second snapshot."""
    assert audit.write(tmp_path, scores(), META, T0) is not None
    assert audit.write(tmp_path, scores(), META, T0 + dt.timedelta(hours=1)) is None
    assert len(audit.manifests(tmp_path)) == 1


def test_a_changed_forecast_chains_to_the_previous_manifest(tmp_path):
    first = audit.write(tmp_path, scores(), META, T0)
    second = audit.write(tmp_path, scores(0.5), META, T0 + dt.timedelta(hours=1))
    m = json.loads(second.read_text())
    assert m["previous_manifest"] == f"manifests/{first.name}"
    assert m["previous_manifest_sha256"] == audit.sha256_file(first)
    assert audit.verify(tmp_path) == 2


def test_a_new_as_of_day_or_model_version_is_a_new_snapshot(tmp_path):
    audit.write(tmp_path, scores(), META, T0)
    assert audit.write(tmp_path, scores(), META | {"as_of": "2027-01-20"}, T0 + dt.timedelta(1))
    assert audit.write(tmp_path, scores(), META | {"model_version": "v1.1.0"}, T0 + dt.timedelta(2))


def test_same_bytes_for_the_same_forecasts(tmp_path):
    a = audit.write(tmp_path / "a", scores(), META, T0)
    audit.write(tmp_path / "b", scores(), META, T0)
    snap = json.loads(a.read_text())["snapshot"]
    assert (tmp_path / "a" / snap).read_bytes() == (tmp_path / "b" / snap).read_bytes()


def test_an_edited_snapshot_breaks_verification(tmp_path):
    path = audit.write(tmp_path, scores(), META, T0)
    snap = tmp_path / json.loads(path.read_text())["snapshot"]
    snap.write_bytes(gzip.compress(b"bill_key\n20271:HB1\n", mtime=0))
    with pytest.raises(audit.AuditError, match="missing or changed"):
        audit.verify(tmp_path)


def test_an_edited_manifest_breaks_the_chain_at_the_next_one(tmp_path):
    first = audit.write(tmp_path, scores(), META, T0)
    audit.write(tmp_path, scores(0.5), META, T0 + dt.timedelta(hours=1))
    first.write_text(first.read_text().replace('"n_rows": 3', '"n_rows": 4'))
    with pytest.raises(audit.AuditError, match="chain is broken"):
        audit.verify(tmp_path)


def test_a_deleted_manifest_breaks_the_chain(tmp_path):
    first = audit.write(tmp_path, scores(), META, T0)
    audit.write(tmp_path, scores(0.5), META, T0 + dt.timedelta(hours=1))
    first.unlink()
    with pytest.raises(audit.AuditError, match="chain is broken"):
        audit.verify(tmp_path)


def test_write_refuses_to_extend_a_broken_chain(tmp_path):
    path = audit.write(tmp_path, scores(), META, T0)
    (tmp_path / json.loads(path.read_text())["snapshot"]).unlink()
    with pytest.raises(audit.AuditError):
        audit.write(tmp_path, scores(0.5), META, T0 + dt.timedelta(hours=1))


def test_two_runs_in_the_same_second_cannot_both_write(tmp_path):
    audit.write(tmp_path, scores(), META, T0)
    with pytest.raises(audit.AuditError, match="exists"):
        audit.write(tmp_path, scores(0.5), META, T0)


def test_a_half_written_file_from_a_crash_is_replaced_not_published(tmp_path):
    stamp = T0.strftime("%Y%m%dT%H%M%SZ")
    leftover = tmp_path / "snapshots" / "2027" / "01" / "20" / f"{stamp}.csv.gz.tmp"
    leftover.parent.mkdir(parents=True)
    leftover.write_bytes(b"half")
    with pytest.raises(audit.AuditError, match="unexpected files"):
        audit.verify(tmp_path)  # a leftover is never mistaken for a snapshot
    leftover.unlink()
    (tmp_path / "manifests").mkdir()
    (tmp_path / "manifests" / f"{stamp}.json.tmp").write_text("{")
    assert audit.write(tmp_path, scores(), META, T0) is not None  # .tmp manifests are ignored
    assert audit.verify(tmp_path) == 1


def test_manifest_metadata_must_name_model_session_and_day(tmp_path):
    with pytest.raises(audit.AuditError, match="lacks as_of"):
        audit.write(tmp_path, scores(), {"model_version": "v1.0.0", "session_code": "20271"}, T0)


def test_delta_24h_is_against_the_previous_days_last_snapshot(tmp_path):
    day1 = META | {"as_of": "2027-01-19"}
    audit.write(tmp_path, scores(0.30), day1, T0 - dt.timedelta(hours=26))
    audit.write(tmp_path, scores(0.40), day1, T0 - dt.timedelta(hours=14))  # the day's last
    path = audit.write(tmp_path, scores(0.45), META | {"as_of": "2027-01-20"}, T0)
    m = json.loads(path.read_text())
    rows = audit.read_snapshot(tmp_path, m)
    assert rows[0]["delta_24h"] == "0.050000"
    assert m["delta_24h_against"] == (T0 - dt.timedelta(hours=14)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_no_delta_after_a_missed_day(tmp_path):
    audit.write(tmp_path, scores(0.3), META | {"as_of": "2027-01-17"}, T0 - dt.timedelta(3))
    path = audit.write(tmp_path, scores(0.4), META | {"as_of": "2027-01-20"}, T0)
    assert audit.read_snapshot(tmp_path, json.loads(path.read_text()))[0]["delta_24h"] == ""


def test_trajectories_take_each_days_last_snapshot_and_todays_rows(tmp_path):
    audit.write(tmp_path, scores(0.30), META, T0 - dt.timedelta(hours=5))
    audit.write(tmp_path, scores(0.35), META, T0 - dt.timedelta(hours=1))
    traj = audit.trajectories(
        tmp_path, "20271", [{"bill_key": "20271:HB1", "as_of": "2027-01-20", "p_law": 0.5}]
    )
    assert traj["20271:HB1"] == [("2027-01-19", 0.36), ("2027-01-20", 0.5)]
    assert audit.trajectories(tmp_path, "20261") == {}


def test_staged_edit_or_deletion_is_refused(tmp_path):
    _, a, _ = clone_pair(tmp_path)
    audit.write(a, scores(), META, T0)
    assert audit.commit_and_push(a, "snapshot", push=False)
    m = audit.manifests(a)[0]
    m.write_text(m.read_text() + " ")
    git(a, "add", "-A")
    with pytest.raises(audit.AuditError, match="only grows"):
        audit.check_staged(a)
    git(a, "reset", "-q", "--hard")
    git(a, "rm", "-q", str(m.relative_to(a)))
    with pytest.raises(audit.AuditError, match="only grows"):
        audit.check_staged(a)


def test_two_runs_at_once_the_second_push_is_rejected(tmp_path):
    """Both runs start from the same head; the first push wins, the second is not a
    fast-forward and fails loud (never forced), so nothing is lost or overwritten."""
    bare, a, b = clone_pair(tmp_path)
    audit.write(a, scores(0.4), META, T0)
    audit.write(b, scores(0.5), META, T0 + dt.timedelta(seconds=5))
    assert audit.commit_and_push(a, "run a")
    with pytest.raises(audit.AuditError, match="push"):
        audit.commit_and_push(b, "run b")
    assert git(bare, "log", "--format=%s", "audit-log").split("\n")[0] == "run a"


def test_nothing_new_commits_nothing(tmp_path):
    _, a, _ = clone_pair(tmp_path)
    assert audit.commit_and_push(a, "empty", push=False) is None


def test_history_check_catches_a_commit_that_deleted_a_file(tmp_path):
    _, a, _ = clone_pair(tmp_path)
    audit.write(a, scores(), META, T0)
    audit.commit_and_push(a, "snapshot")
    assert audit.check_history(a) == 2
    git(a, "rm", "-q", "-r", "manifests")
    git(a, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "remove")
    with pytest.raises(audit.AuditError, match="edits or deletes"):
        audit.check_history(a)


def test_a_rehearsal_before_the_audit_log_branch_exists_checks_an_empty_repository(tmp_path):
    """The first rehearsal from release-v1 (run 51842830751) stopped at `verify --git`: with no
    `audit-log` branch yet the workflow starts from `git init`, and `git log HEAD` fails on a
    repository with no commit. Empty, then after the rehearsal's local commit, both verify."""
    empty = tmp_path / "audit"
    git(tmp_path, "init", "-q", "-b", "audit-log", str(empty))
    assert audit.main(["verify", "--audit-dir", str(empty), "--git"]) == 0
    assert audit.check_history(empty) == 0
    audit.write(empty, scores(), META, T0)
    assert audit.commit_and_push(empty, "rehearsal check", push=False)
    assert audit.main(["verify", "--audit-dir", str(empty), "--git"]) == 0
    assert audit.check_history(empty) == 1


def test_trajectory_points_stay_in_date_order_when_todays_day_is_earlier(tmp_path):
    """If a run ever carries an as-of day before the last snapshot's, its point is sorted into
    place, never appended after a later day (the scoring step holds such a run anyway)."""
    audit.write(tmp_path, scores(0.30), {**META, "as_of": "2027-01-20"}, T0)
    today = [{"bill_key": "20271:HB1", "as_of": "2027-01-19", "p_law": 0.5}]
    points = audit.trajectories(tmp_path, "20271", today)["20271:HB1"]
    assert [d for d, _ in points] == sorted(d for d, _ in points)
