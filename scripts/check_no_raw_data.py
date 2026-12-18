"""Refuse to commit raw LIS or LegiScan data, or a secret (Phase 1, D-34.7; invariant 6).

    uv run python scripts/check_no_raw_data.py            # check this repository's index
    uv run python scripts/check_no_raw_data.py --repo DIR # check another checkout

Why: the LIS terms allow us to publish derived data only, never the raw CSV files, and this
repository is public. `.gitignore` already keeps `data/raw/` out, but a file can still be added
with `git add -f`, copied somewhere else in the tree, or renamed. This script looks at what git
would actually commit: every path in the index (tracked files plus staged new ones), read as the
staged bytes, not the working-tree copy. It fails if:

1. a path sits under `data/raw/`;
2. a text file of any name looks like an LIS CSV: its header holds every column of one of our LIS
   contracts, or it has the headerless Vote.csv shape (every line a quoted id, optionally
   followed by quoted member-id, vote pairs such as `"H0172","Y"`);
3. a file is LegiScan data: a ZIP holding `bill/`, `people/` or `vote/` JSON files, or a JSON file
   shaped like a LegiScan object (`{"bill": ...}`, `{"person": ...}`, `{"roll_call": ...}`) or an
   API response (`datasetlist`, `dataset`);
4. a file contains the value of `LEGISCAN_API_KEY`, when that variable is set;
5. a path matches this clone's `.git/info/exclude`, the list of files kept on this machine only.

The synthetic test fixtures in `tests/fixtures/` have LIS and LegiScan shapes on purpose. They are
allowed only if `tests/fixtures/make_fixtures.py` regenerates them byte for byte, which proves
they are invented and not a real file dropped into that folder.

Exit code 1 lists every problem; 0 means the index is clean. The pre-commit hook runs this
before every commit, and Phase 5 runs it in CI.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
FIXTURES = Path("tests/fixtures")

# Vote.csv lines, judged by shape rather than by id format, because the id format changes by
# era and chamber (`H0101V0001`, `2510002`, `26110000`, `SV901`, `10458X`, `SV1X`, ...): a
# quoted id that contains a digit, then zero or more quoted (member id, one-letter vote) pairs.
_VOTE_LINE = re.compile(
    r'^\ufeff?\s*"[A-Z0-9]*\d[A-Z0-9]*"(?:\s*,\s*"[HS]\d{3,4}"\s*,\s*"[A-Z]")*\s*$'
)
# Files whose content is code or prose we write ourselves; every other file is sniffed.
_NOT_DATA = {".py", ".md", ".yaml", ".yml", ".toml", ".sh", ".lock", ".cfg", ".ini"}
_LEGISCAN_OBJECT_KEYS = {"bill", "person", "roll_call"}
_LEGISCAN_API_KEYS = {"datasetlist", "dataset", "masterlist"}


def index_paths(repo: Path) -> list[str]:
    """Every path git would commit: tracked files plus staged additions."""
    return list(index_blobs(repo))


def index_blobs(repo: Path) -> dict[str, bytes]:
    """Path -> the staged bytes git would commit (read from the index, not the working tree).

    Reading the index matters: a file can be staged and then edited or deleted in the working
    tree, and what gets committed is the staged copy.
    """
    listing = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z", "--stage"], capture_output=True, check=True
    ).stdout.decode()
    entries = []
    for rec in filter(None, listing.split("\0")):
        meta, path = rec.split("\t", 1)
        mode, sha, _stage = meta.split()
        if mode != "160000":  # skip submodules (no blob)
            entries.append((path, sha))
    if not entries:
        return {}
    batch = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "--batch"],
        input="".join(f"{sha}\n" for _, sha in entries).encode(),
        capture_output=True,
        check=True,
    ).stdout
    out: dict[str, bytes] = {}
    pos = 0
    for path, _ in entries:
        header_end = batch.index(b"\n", pos)
        size = int(batch[pos:header_end].split()[2])
        start = header_end + 1
        out[path] = batch[start : start + size]
        pos = start + size + 1  # the blob is followed by a newline
    return out


def locally_excluded(repo: Path) -> list[str]:
    """Tracked paths that match `.git/info/exclude` (files meant to stay on this machine)."""
    exclude = repo / ".git" / "info" / "exclude"
    if not exclude.exists():
        return []
    out = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z", "--cached", "--ignored", "-X", str(exclude)],
        capture_output=True,
        check=True,
    ).stdout
    return [p for p in out.decode().split("\0") if p]


def lis_headers(repo: Path) -> list[tuple[str, frozenset[str]]]:
    """The column set of every LIS contract, lower-cased: (contract name, columns)."""
    out = []
    for path in sorted((repo / "ingest" / "contracts").glob("lis_*/*.yaml")):
        c = yaml.safe_load(path.read_text(encoding="utf-8"))
        if c.get("layout", "header") == "header":
            cols = frozenset(col["name"].lower() for col in c["columns"])
            out.append((f"{c['era']}/{c['file']}", cols))
    return out


def _header(data: bytes) -> list[str]:
    text = data[:65536].decode("utf-8-sig", errors="replace")
    first = text.splitlines()[0] if text.strip() else ""
    cells = next(csv.reader(io.StringIO(first), skipinitialspace=True), [])
    return [c.strip().strip('"').strip().lower() for c in cells]


def looks_like_lis_csv(data: bytes, headers: list[tuple[str, frozenset[str]]]) -> str | None:
    """Name the LIS contract a CSV matches, or None."""
    cols = set(_header(data))
    for name, expected in headers:
        if expected <= cols:
            return name
    lines = [ln for ln in data[:65536].decode("utf-8-sig", "replace").splitlines() if ln.strip()]
    if lines and all(_VOTE_LINE.match(ln) for ln in lines[:20]):
        return "Vote (headerless vote-id lines)"
    return None


def looks_like_legiscan(path: str, data: bytes) -> str | None:
    """Describe the LegiScan data a file holds, or None."""
    if path.lower().endswith(".zip") or data[:4] == b"PK\x03\x04":
        try:
            names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        except zipfile.BadZipFile:
            return None
        hits = [n for n in names if re.search(r"(^|/)(bill|people|vote)/[^/]+\.json$", n)]
        return f"LegiScan dataset ZIP ({len(hits)} object files)" if hits else None
    if path.lower().endswith(".json"):
        try:
            obj = json.loads(data)
        except (ValueError, UnicodeDecodeError):
            return None
        if isinstance(obj, dict):
            keys = set(obj)
            if len(keys) == 1 and keys <= _LEGISCAN_OBJECT_KEYS:
                return f"LegiScan {next(iter(keys))} object"
            if keys & _LEGISCAN_API_KEYS and obj.get("status") in ("OK", "ERROR"):
                return "LegiScan API response"
    return None


def regenerated_fixtures(repo: Path) -> dict[str, bytes]:
    """What `make_fixtures.write_all` produces, keyed by repo-relative path."""
    script = repo / FIXTURES / "make_fixtures.py"
    if not script.exists():
        return {}
    spec = importlib.util.spec_from_file_location("_make_fixtures", script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with tempfile.TemporaryDirectory() as tmp:
        written = module.write_all(Path(tmp))
        return {(FIXTURES / p.relative_to(tmp)).as_posix(): p.read_bytes() for p in written}


def find_problems(repo: Path, api_key: str | None = None) -> list[str]:
    """Every reason the index must not be committed (an empty list means clean)."""
    problems: list[str] = []
    headers = lis_headers(repo)
    fixtures: dict[str, bytes] | None = None  # built only if a fixture needs checking
    key = (api_key or "").strip()
    key_bytes = key.encode() if len(key) >= 8 else None

    for rel, data in index_blobs(repo).items():
        if rel == "data/raw" or rel.startswith("data/raw/"):
            problems.append(f"{rel}: under data/raw/ (raw files are never committed)")
            continue
        if key_bytes and key_bytes in data:
            problems.append(f"{rel}: contains the value of LEGISCAN_API_KEY")
        what = None
        match = looks_like_legiscan(rel, data)
        if match:
            what = f"looks like {match}"
        elif Path(rel).suffix.lower() not in _NOT_DATA and b"\0" not in data[:8192]:
            # Any text file, whatever its name: a renamed export is still an LIS file.
            match = looks_like_lis_csv(data, headers)
            what = f"looks like an LIS CSV ({match})" if match else None
        if what and rel.startswith(f"{FIXTURES.as_posix()}/"):
            if fixtures is None:
                fixtures = regenerated_fixtures(repo)
            if fixtures.get(rel) == data:
                continue  # synthetic: make_fixtures.py reproduces it exactly
            what += "; under tests/fixtures/ but not reproduced by make_fixtures.py"
        if what:
            problems.append(f"{rel}: {what}")

    for rel in locally_excluded(repo):
        problems.append(f"{rel}: tracked, but .git/info/exclude keeps it on this machine only")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", type=Path, default=REPO, help="checkout to inspect")
    args = ap.parse_args(argv)
    problems = find_problems(args.repo.resolve(), os.environ.get("LEGISCAN_API_KEY"))
    if problems:
        print("check_no_raw_data: refusing to commit:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1
    print(f"check_no_raw_data: ok ({len(index_paths(args.repo.resolve()))} paths checked)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
