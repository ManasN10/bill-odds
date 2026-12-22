"""Keep the raw archive in step with the private R2 bucket (D-04, D-52).

    uv run python -m ingest.archive_sync pull     # bucket -> data/raw/ (before ingesting)
    uv run python -m ingest.archive_sync push     # data/raw/ -> bucket (after ingesting)
    uv run python -m ingest.archive_sync status   # what each side holds, changes nothing

Why it exists. A GitHub Actions run starts from an empty checkout, but the warehouse needs the
whole archive: every closed session, and every hourly version of the live files (D-34.4, D-36).
The bucket is the archive's shared home. The owner's Mac and CI both pull before they fetch from
LIS and push after, so each sees the other's versions, and a conditional GET never downloads a
version the other side already archived.

What is synced. The archive is `data/raw/_manifest.jsonl` plus every file its lines name
(`archive_path`). Nothing else: `validated/` is rebuilt from the archive by `ingest.run`, and
the Phase 0 recon folders are not pipeline input.

Bucket layout (the same keys as `data/raw/`, D-04):
- `<archive_path>`, e.g. `lis/20271/Bills/20261218T004425Z__1a2b3c4d5e6f.csv`;
- `_manifest/<UTC stamp>__<sha12>.jsonl`: manifest segments, see below.

Write-once. Every upload is a conditional PUT (`If-None-Match: *`), which R2 evaluates
atomically: an existing key is never replaced, even by two writers at once. Archive names carry
the fetch time and hash, so the same key always means the same bytes.

Why manifest segments, not one `_manifest.jsonl` object. Two machines append to the manifest. A
single object would have to be overwritten on every push, and two pushes at once would lose one
side's lines. Instead each push uploads the lines the bucket lacks as a new segment; nothing is
ever overwritten, and the manifest is the union of all segments. Every line is canonical JSON
(sorted keys, written by `fetch.append_manifest`), so the union is a plain set union, and the
merged file is sorted by `fetched_at_utc`, the order `fetch.last_entry` relies on.

Integrity. Every downloaded archive file must match the SHA-256 its manifest line records, and a
manifest line whose file is in neither place stops the pull (invariant 9: fail loud).

Credentials come from the environment (invariant 8): `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`,
`R2_SECRET_ACCESS_KEY`, `R2_BUCKET`.

Exit codes: 0 done, 1 integrity failure, 3 lock not free in time, 4 not configured.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ingest import settings
from ingest.fetch import utc_now, write_once

SEGMENT_PREFIX = "_manifest/"
ENV_VARS = ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET")
EXIT_INTEGRITY = 1
EXIT_LOCK = 3  # the same code ingest.run uses when another run holds the lock
EXIT_NOT_CONFIGURED = 4

log = logging.getLogger("ingest.archive_sync")


class NotConfiguredError(RuntimeError):
    """One or more R2 environment variables are missing."""


class IntegrityError(RuntimeError):
    """An archive file is missing everywhere, or its bytes do not match the manifest."""


# --- The bucket ---------------------------------------------------------------------------------


class Store(Protocol):
    """The three bucket operations the sync needs. Tests use an in-memory store."""

    def list_keys(self) -> set[str]: ...
    def get(self, key: str) -> bytes: ...
    def put_new(self, key: str, data: bytes) -> bool:
        """Upload only if the key is absent; False (and nothing written) if it exists."""
        ...


class R2Store:
    """Cloudflare R2 through its S3-compatible API (region `auto`)."""

    def __init__(self, env: dict[str, str] | None = None) -> None:
        import boto3  # imported here so tests and offline commands never need it loaded
        from botocore.config import Config

        env = os.environ if env is None else env
        missing = [v for v in ENV_VARS if not env.get(v)]
        if missing:
            raise NotConfiguredError(
                "R2 is not configured; set " + ", ".join(missing) + " (D-04, D-52)"
            )
        self.bucket = env["R2_BUCKET"]
        self.client = boto3.client(
            "s3",
            endpoint_url=f"https://{env['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
            region_name="auto",
            aws_access_key_id=env["R2_ACCESS_KEY_ID"],
            aws_secret_access_key=env["R2_SECRET_ACCESS_KEY"],
            # Send and check checksums only where S3 requires them; newer boto3 versions add
            # them to every request by default, which S3-compatible stores may not accept.
            config=Config(
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
                retries={"max_attempts": 5, "mode": "standard"},
            ),
        )

    def list_keys(self) -> set[str]:
        out: set[str] = set()
        for page in self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket):
            out.update(obj["Key"] for obj in page.get("Contents", []))
        return out

    def get(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def put_new(self, key: str, data: bytes) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=data, IfNoneMatch="*")
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("PreconditionFailed", "412"):
                return False
            raise
        return True


# --- The manifest -------------------------------------------------------------------------------


def manifest_lines(text: str) -> set[str]:
    """The non-empty lines of a manifest or segment, without their newlines."""
    return {line for line in text.splitlines() if line.strip()}


def merge_order(lines: Iterable[str]) -> list[str]:
    """Union of manifest lines in time order (ties broken by the line text, for determinism)."""
    return sorted(set(lines), key=lambda line: (json.loads(line)["fetched_at_utc"], line))


def archived_files(lines: Iterable[str]) -> dict[str, str]:
    """{archive_path: sha256} for every line that archived a new version.

    A 304 line repeats the previous version's path, so only `changed` lines count.
    """
    out = {}
    for line in lines:
        e = json.loads(line)
        if e.get("changed") and e.get("status") == 200 and e.get("archive_path"):
            out[e["archive_path"]] = e["sha256"]
    return out


def segment_key(lines: list[str], now_stamp: str) -> str:
    body = "".join(line + "\n" for line in lines).encode()
    return f"{SEGMENT_PREFIX}{now_stamp}__{hashlib.sha256(body).hexdigest()[:12]}.jsonl"


def segment_cache(raw: Path) -> Path:
    """Local copies of the bucket's segments, so a pull downloads each segment once."""
    return raw / "_manifest_segments"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# --- Pull and push ------------------------------------------------------------------------------


@dataclass
class SyncResult:
    files: int = 0  # archive files transferred
    segments: int = 0  # manifest segments transferred
    lines_added: int = 0  # pull: manifest lines new to this machine


def fetch_segments(store: Store, remote: set[str], raw: Path) -> set[str]:
    """Download the segments not cached yet; return every line the bucket's manifest holds."""
    cache = segment_cache(raw)
    lines: set[str] = set()
    for key in sorted(k for k in remote if k.startswith(SEGMENT_PREFIX)):
        local = cache / key.removeprefix(SEGMENT_PREFIX)
        if not local.exists():
            write_once(local, store.get(key))
        lines |= manifest_lines(local.read_text(encoding="utf-8"))
    return lines


def pull(store: Store, raw: Path) -> SyncResult:
    """Bring the bucket's manifest lines and archive files to this machine."""
    result = SyncResult()
    remote = store.list_keys()
    cache = segment_cache(raw)
    before = len(list(cache.glob("*.jsonl"))) if cache.exists() else 0
    remote_lines = fetch_segments(store, remote, raw)
    result.segments = len(list(cache.glob("*.jsonl"))) - before if cache.exists() else 0

    path = raw / "_manifest.jsonl"
    local_lines = manifest_lines(path.read_text(encoding="utf-8")) if path.exists() else set()
    merged = merge_order(local_lines | remote_lines)
    result.lines_added = len(merged) - len(local_lines)
    if result.lines_added:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(path, "".join(line + "\n" for line in merged))

    for rel, sha in sorted(archived_files(merged).items()):
        target = raw / rel
        if target.exists():
            continue
        if rel not in remote:
            raise IntegrityError(f"{rel} is in the manifest but not in data/raw/ or the bucket")
        data = store.get(rel)
        if _sha256(data) != sha:
            raise IntegrityError(f"{rel}: the bucket's bytes do not match the manifest's SHA-256")
        write_once(target, data)
        result.files += 1
    return result


def push(store: Store, raw: Path) -> SyncResult:
    """Upload the archive files and manifest lines the bucket does not have yet.

    Files go first and the manifest segment last, so a segment never names a file the bucket
    lacks, even if the push stops halfway.
    """
    result = SyncResult()
    path = raw / "_manifest.jsonl"
    if not path.exists():
        return result
    local_lines = manifest_lines(path.read_text(encoding="utf-8"))
    remote = store.list_keys()
    for rel, sha in sorted(archived_files(local_lines).items()):
        if rel in remote:
            continue
        data = (raw / rel).read_bytes()
        if _sha256(data) != sha:
            raise IntegrityError(f"{rel}: the local bytes do not match the manifest's SHA-256")
        if store.put_new(rel, data):
            result.files += 1

    new = merge_order(local_lines - fetch_segments(store, remote, raw))
    if new:
        key = segment_key(new, utc_now().strftime("%Y%m%dT%H%M%SZ"))
        body = "".join(line + "\n" for line in new).encode()
        if store.put_new(key, body):
            result.segments += 1
        write_once(segment_cache(raw) / key.removeprefix(SEGMENT_PREFIX), body)
    return result


def status(store: Store, raw: Path) -> dict[str, int]:
    """Counts on each side, for a quick look before or after a sync."""
    remote = store.list_keys()
    path = raw / "_manifest.jsonl"
    local_lines = manifest_lines(path.read_text(encoding="utf-8")) if path.exists() else set()
    files = archived_files(local_lines)
    return {
        "local_manifest_lines": len(local_lines),
        "local_archive_files": len(files),
        "bucket_objects": len(remote),
        "bucket_segments": sum(k.startswith(SEGMENT_PREFIX) for k in remote),
        "local_files_not_in_bucket": sum(rel not in remote for rel in files),
    }


# --- Command line -------------------------------------------------------------------------------


def main(argv: list[str] | None = None, *, store: Store | None = None) -> int:
    from ingest.run import LockTimeout, run_lock  # the same lock as ingestion (D-34.2)

    ap = argparse.ArgumentParser(prog="ingest.archive_sync", description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=("pull", "push", "status"))
    ap.add_argument("--lock-timeout", type=float, default=1800)
    ap.add_argument(
        "--expect-archive", action="store_true",
        help="pull: fail if the bucket holds no manifest (CI must never start from nothing)",
    )  # fmt: skip
    args = ap.parse_args(argv)
    if not logging.getLogger().handlers:
        fmt = "%(asctime)s level=%(levelname)s %(message)s"
        logging.basicConfig(level=logging.INFO, format=fmt)
    raw = settings.raw_dir()
    try:
        store = store or R2Store()
        if args.command == "status":
            counts = status(store, raw)
            log.info("event=status %s", " ".join(f"{k}={v}" for k, v in counts.items()))
            return 0
        if args.expect_archive and not any(k.startswith(SEGMENT_PREFIX) for k in store.list_keys()):
            raise IntegrityError("the bucket holds no manifest; run `archive_sync push` first")
        # Hold the ingest lock: a pull rewrites the manifest, which an ingest run appends to.
        with run_lock(args.lock_timeout):
            r = pull(store, raw) if args.command == "pull" else push(store, raw)
    except NotConfiguredError as exc:
        log.error("event=not_configured error=%s", exc)
        return EXIT_NOT_CONFIGURED
    except IntegrityError as exc:
        log.error("event=integrity_failed error=%s", exc)
        return EXIT_INTEGRITY
    except LockTimeout as exc:
        log.error("event=lock_timeout error=%s", exc)
        return EXIT_LOCK
    log.info(
        "event=%s files=%d segments=%d lines_added=%d",
        args.command,
        r.files,
        r.segments,
        r.lines_added,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
