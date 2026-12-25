"""The immutable audit log (D-09, invariant 5): published forecasts on the `audit-log` branch.

    python -m pipeline.audit write  --audit-dir audit --run-dir <the scoring step's folder>
    python -m pipeline.audit verify --audit-dir audit [--git]
    python -m pipeline.audit commit --audit-dir audit --message "..." [--no-push]

**Layout** of the branch (an orphan branch: it shares no history with the code):
- `snapshots/YYYY/MM/DD/<stamp>.csv.gz`: one row per bill, gzipped with mtime 0, so the same
  forecasts give the same bytes;
- `manifests/<stamp>.json`: what the snapshot is (model version, as-of day, row count), its
  SHA-256, and the SHA-256 of the previous manifest. Each manifest names the one before it, so
  removing or editing any earlier snapshot breaks the chain from that point on (a hash chain).
  The pipeline then attests the manifest (Sigstore), which fixes when it existed.

**The 24-hour change** is today's forecast minus the previous as-of day's last published one,
the same number the site shows (it reads the same snapshots as the bill's trajectory).

**When a snapshot is written.** Only when the forecasts differ from the head snapshot (a
probability, a status, a stage, the as-of day or the model version), so an hourly run with
nothing new adds nothing. That also makes a retry safe: rerunning after a run that pushed its
snapshot but failed to deploy finds the same forecasts and writes nothing.

**Never edited.** Writing goes to a temporary name and is renamed into place; an existing file is
never overwritten. `check-staged` refuses a commit that modifies or deletes a file, and `verify
--git` refuses a history in which any commit did; CI runs it on every push to the code.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

log = logging.getLogger("pipeline.audit")

SNAPSHOT_COLUMNS = (
    "bill_key",
    "model_version",
    "as_of",
    "generated_at_utc",
    "status",
    "current_stage",
    "p_law",
    "p1",
    "p2",
    "p3",
    "p4",
    "delta_24h",
)
# The columns that make two snapshots "the same forecasts"; the stamps and the 24-hour change
# follow from when the run happened, not from what it forecast.
SAME_IF = (
    "bill_key",
    "model_version",
    "as_of",
    "status",
    "current_stage",
    "p_law",
    "p1",
    "p2",
    "p3",
    "p4",
)
MANIFEST_SCHEMA = 1


class AuditError(RuntimeError):
    """The audit log is not as it must be: stop before publishing anything."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def fmt(v) -> str:
    """Six decimals for probabilities, as the site's reconciliation compares them."""
    return "" if v is None else f"{v:.6f}" if isinstance(v, float) else str(v)


def manifests(audit_dir: Path) -> list[Path]:
    """Finished manifests, oldest first (the stamp sorts by time)."""
    folder = audit_dir / "manifests"
    return sorted(folder.glob("*.json")) if folder.exists() else []


def head(audit_dir: Path) -> tuple[Path, dict] | None:
    found = manifests(audit_dir)
    return (found[-1], json.loads(found[-1].read_text())) if found else None


def read_snapshot(audit_dir: Path, manifest: dict) -> list[dict]:
    with gzip.open(audit_dir / manifest["snapshot"], "rt", newline="") as fh:
        return list(csv.DictReader(fh))


def _rows_text(rows: list[dict]) -> list[dict]:
    return [{c: fmt(r.get(c)) for c in SNAPSHOT_COLUMNS} for r in rows]


def same_forecasts(a: list[dict], b: list[dict]) -> bool:
    key = lambda rows: sorted(tuple(r[c] for c in SAME_IF) for r in rows)  # noqa: E731
    return key(_rows_text(a)) == key(_rows_text(b))


def previous_for_delta(audit_dir: Path, as_of: dt.date, now: dt.datetime) -> dict | None:
    """The last snapshot of the previous as-of day generated before `now`: the forecast the site
    showed for that day, so the snapshot's delta_24h equals the site's 24-hour change (both are
    today minus the previous day's published point). None after a missed day, so a two-day
    change is never labelled 24 hours (D-56)."""
    best = None
    for path in manifests(audit_dir):
        m = json.loads(path.read_text())
        t = dt.datetime.fromisoformat(m["generated_at_utc"].replace("Z", "+00:00"))
        if m["as_of"] == str(as_of - dt.timedelta(days=1)) and t < now:
            best = m  # manifests sort by time, so the last match is the day's last
    return best


def snapshot_rows(scores: list[dict], meta: dict, now: dt.datetime, prev: dict[str, str]) -> list:
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = []
    for s in sorted(scores, key=lambda s: s["bill_key"]):
        p = s.get("p_law")
        before = prev.get(s["bill_key"])
        delta = p - float(before) if p is not None and before else None
        rows.append(
            {
                "bill_key": s["bill_key"],
                "model_version": meta["model_version"],
                "as_of": meta["as_of"],
                "generated_at_utc": stamp,
                "status": s["status"],
                "current_stage": s.get("current_stage"),
                "p_law": p,
                **{f"p{j}": s.get(f"p{j}") for j in (1, 2, 3, 4)},
                "delta_24h": delta,
            }
        )
    return rows


def _write_new(path: Path, data: bytes) -> None:
    """Write a file that must not exist yet, through a temporary name (atomic rename)."""
    if path.exists():
        raise AuditError(f"{path} exists: the audit log is never overwritten")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)  # a leftover from a run that stopped halfway
    tmp.write_bytes(data)
    tmp.replace(path)


def write(audit_dir: Path, scores: list[dict], meta: dict, now: dt.datetime) -> Path | None:
    """Write a snapshot and its manifest if the forecasts changed; return the manifest path, or
    None when they did not. `meta` needs model_version, session_code and as_of (a date string);
    the rest is recorded as given."""
    for key in ("model_version", "session_code", "as_of"):
        if key not in meta:
            raise AuditError(f"manifest metadata lacks {key}")
    verify(audit_dir)  # never extend a broken chain
    as_of = dt.date.fromisoformat(meta["as_of"])
    prev_meta = previous_for_delta(audit_dir, as_of, now)
    prev = (
        {r["bill_key"]: r["p_law"] for r in read_snapshot(audit_dir, prev_meta)}
        if prev_meta
        else {}
    )
    rows = snapshot_rows(scores, meta, now, prev)
    last = head(audit_dir)
    if last is not None and same_forecasts(rows, read_snapshot(audit_dir, last[1])):
        log.info("event=unchanged head=%s", last[0].name)
        return None
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=SNAPSHOT_COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows(_rows_text(rows))
    data = gzip.compress(buf.getvalue().encode(), mtime=0)
    snap_rel = f"snapshots/{now:%Y/%m/%d}/{stamp}.csv.gz"
    manifest = {
        **meta,
        "schema": MANIFEST_SCHEMA,
        "generated_at_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "snapshot": snap_rel,
        "snapshot_sha256": sha256_bytes(data),
        "n_rows": len(rows),
        "n_forecasts": sum(r["p_law"] is not None for r in rows),
        "previous_manifest": last and f"manifests/{last[0].name}",
        "previous_manifest_sha256": last and sha256_file(last[0]),
        "delta_24h_against": prev_meta and prev_meta["generated_at_utc"],
    }
    man_path = audit_dir / "manifests" / f"{stamp}.json"
    if man_path.exists():
        raise AuditError(f"{man_path} exists: two runs in the same second")
    _write_new(audit_dir / snap_rel, data)  # the snapshot first: a manifest never names a
    _write_new(man_path, (json.dumps(manifest, indent=1, sort_keys=True) + "\n").encode())
    log.info("event=snapshot manifest=%s rows=%d", man_path.name, len(rows))
    return man_path


def verify(audit_dir: Path) -> int:
    """Every manifest names the one before it by hash and its snapshot matches its hash.
    Returns the number of manifests; raises AuditError at the first break."""
    found = manifests(audit_dir)
    previous = None
    for path in found:
        m = json.loads(path.read_text())
        expected = previous and sha256_file(previous)
        if m.get("previous_manifest_sha256") != expected:
            raise AuditError(
                f"{path.name}: the chain is broken (it names "
                f"{str(m.get('previous_manifest_sha256'))[:12]}, the manifest "
                f"before it hashes to {str(expected)[:12]})"
            )
        snap = audit_dir / m["snapshot"]
        if not snap.exists() or sha256_file(snap) != m["snapshot_sha256"]:
            raise AuditError(f"{path.name}: {m['snapshot']} is missing or changed")
        previous = path
    folder = audit_dir / "snapshots"
    files = folder.rglob("*") if folder.exists() else []
    stray = [p for p in files if p.is_file() and not p.name.endswith(".csv.gz")]
    if stray:
        raise AuditError(f"unexpected files under snapshots/: {[str(p) for p in stray[:3]]}")
    return len(found)


def _git(audit_dir: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(audit_dir), *args], capture_output=True, text=True)
    if out.returncode:
        raise AuditError(f"git {' '.join(args)} failed: {out.stderr.strip()}")
    return out.stdout


def check_staged(audit_dir: Path) -> list[str]:
    """The staged change adds files only; returns them. Raises on a modification or deletion,
    the pre-push check the pipeline runs before it commits."""
    lines = _git(audit_dir, "diff", "--cached", "--name-status", "--no-renames").splitlines()
    bad = [line for line in lines if not line.startswith("A\t")]
    if bad:
        raise AuditError(f"the audit log only grows; this change edits or deletes: {bad[:5]}")
    return [line.split("\t", 1)[1] for line in lines]


def commit_and_push(
    audit_dir: Path,
    message: str,
    *,
    push: bool = True,
    remote: str = "origin",
    branch: str = "audit-log",
) -> str | None:
    """Commit the new files and push them; returns the commit, or None with nothing new.

    The push is never forced. If another run pushed first (two runs at once), the remote
    rejects this one as not a fast-forward and the run fails loud; the workflow's concurrency
    group should make that impossible, so a rejection means something is wrong."""
    folders = [f for f in ("snapshots", "manifests") if (audit_dir / f).exists()]
    if folders:
        _git(audit_dir, "add", "--", *folders)
    if not check_staged(audit_dir):
        return None
    _git(
        audit_dir,
        "-c",
        "user.name=bill-odds-pipeline",
        "-c",
        "user.email=pipeline@users.noreply.github.com",
        "commit",
        "-q",
        "-m",
        message,
    )
    sha = _git(audit_dir, "rev-parse", "HEAD").strip()
    if push:
        _git(audit_dir, "push", remote, f"HEAD:refs/heads/{branch}")
    return sha


def check_history(audit_dir: Path) -> int:
    """No commit on the branch ever modified, renamed or deleted a file; returns the commit
    count. Run by CI, after branch protection (no force pushes) as a second line.

    A repository with no commit yet has no history to check (0). That is the rehearsal's local
    stand-in before the owner creates `audit-log` (pipeline.yml); a publishing run refuses to
    start without the real branch, so it never reaches this case."""
    has_commit = subprocess.run(["git", "-C", str(audit_dir), "rev-parse", "--verify", "-q",
                                 "HEAD"], capture_output=True).returncode == 0  # fmt: skip
    if not has_commit:
        return 0
    out = _git(
        audit_dir,
        "log",
        "--format=%H",
        "--diff-filter=MDRT",
        "--no-renames",
        "--name-status",
        "HEAD",
    )
    if out.strip():
        raise AuditError(f"the audit-log history edits or deletes files:\n{out[:800]}")
    return len(_git(audit_dir, "rev-list", "HEAD").split())


def trajectories(audit_dir: Path, session_code: str, today_rows: list[dict] | None = None):
    """Each bill's published path: per as-of day, the last snapshot's p_law. These are the
    forecasts readers actually saw, unlike a back-cast over the bill's history."""
    by_day: dict[str, dict] = {}
    for path in manifests(audit_dir):
        m = json.loads(path.read_text())
        if m.get("session_code") == session_code:
            by_day[m["as_of"]] = m  # later manifests of the same day replace earlier ones
    out: dict[str, list[tuple[str, float]]] = {}
    for day in sorted(by_day):
        for r in read_snapshot(audit_dir, by_day[day]):
            if r["p_law"]:
                out.setdefault(r["bill_key"], []).append((day, float(r["p_law"])))
    for r in today_rows or []:
        if r.get("p_law") is not None:
            points = [pt for pt in out.get(r["bill_key"], []) if pt[0] != r["as_of"]]
            out[r["bill_key"]] = sorted([*points, (r["as_of"], float(r["p_law"]))])
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline.audit", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write", help="add a snapshot if the forecasts changed")
    w.add_argument("--audit-dir", type=Path, required=True)
    w.add_argument("--run-dir", type=Path, required=True, help="the scoring step's output folder")
    v = sub.add_parser("verify", help="check the hash chain (and, with --git, the history)")
    v.add_argument("--audit-dir", type=Path, required=True)
    v.add_argument("--git", action="store_true")
    c = sub.add_parser("check-staged", help="refuse a staged edit or deletion")
    c.add_argument("--audit-dir", type=Path, required=True)
    p = sub.add_parser("commit", help="commit the new files and push (never forced)")
    p.add_argument("--audit-dir", type=Path, required=True)
    p.add_argument("--message", required=True)
    p.add_argument("--no-push", action="store_true", help="commit only (rehearsals)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    try:
        if args.cmd == "verify":
            n = verify(args.audit_dir)
            commits = check_history(args.audit_dir) if args.git else None
            log.info("event=verified manifests=%d commits=%s", n, commits)
        elif args.cmd == "check-staged":
            log.info("event=staged_add_only files=%d", len(check_staged(args.audit_dir)))
        elif args.cmd == "commit":
            sha = commit_and_push(args.audit_dir, args.message, push=not args.no_push)
            log.info("event=committed sha=%s pushed=%s", sha, str(not args.no_push).lower())
        else:
            run = json.loads((args.run_dir / "scores.json").read_text())
            now = dt.datetime.fromisoformat(run["generated_at_utc"].replace("Z", "+00:00"))
            path = write(args.audit_dir, run["scores"], run["manifest"], now)
            out = os.environ.get("GITHUB_OUTPUT")
            if out:
                with open(out, "a", encoding="utf-8") as fh:
                    fh.write(f"written={'true' if path else 'false'}\n")
                    found = manifests(args.audit_dir)
                    fh.write(f"head={found[-1] if found else ''}\n")
                    snap = json.loads(found[-1].read_text())["snapshot"] if found else ""
                    fh.write(f"snapshot={args.audit_dir / snap if snap else ''}\n")
    except AuditError as e:
        log.error("event=audit_error error=%s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
