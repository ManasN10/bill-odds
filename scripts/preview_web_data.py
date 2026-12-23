"""Copy the candidate dry run's web data into the website, to preview the site locally.

    uv run python scripts/preview_web_data.py            # the latest override run, else live
    uv run python scripts/preview_web_data.py --from data/_local/live/web/data

The candidate is not published until the v1.0 freeze (Phase 7), but the site is built against
its data in Phase 4, because only the staged model has stage probabilities and drivers. This
copies the dry run's tree (`model.score_live --model candidate --dry-run`) into
web/public/data/, which is gitignored and never deployed from here: the deploy pipeline
regenerates it from the baseline on every run.

Refuses a tree that is not marked as a preview (meta.json `preview`), so published data is
never mistaken for a preview or the other way round. Each file is checked against its contract
before the swap, as `model.publish` does.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from model import publish  # noqa: E402

CANDIDATES = (
    REPO_ROOT / "data" / "_local" / "live" / "override" / "web" / "data",
    REPO_ROOT / "data" / "_local" / "live" / "web" / "data",
)


def newest_tree() -> Path:
    found = [p for p in CANDIDATES if (p / "meta.json").exists()]
    if not found:
        raise SystemExit("no dry-run web tree: run model.score_live --model candidate --dry-run")
    return max(found, key=lambda p: (p / "meta.json").stat().st_mtime)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from", dest="source", type=Path, help="a dry run's web/data folder")
    args = parser.parse_args(argv)
    source = args.source or newest_tree()
    meta = json.loads((source / "meta.json").read_text())
    if not meta.get("preview"):
        raise SystemExit(f"{source} is not marked as a preview; refusing to copy it")
    checks = publish.validators()
    files = sorted(source.rglob("*.json"))
    for f in files:
        rel = str(f.relative_to(source))
        checks[publish.schema_name(rel)].validate(json.loads(f.read_text()))
    target = publish.WEB_DATA
    staging = target.with_name("data.staging")
    shutil.rmtree(staging, ignore_errors=True)
    shutil.copytree(source, staging)
    old = target.with_name("data.old")
    shutil.rmtree(old, ignore_errors=True)
    if target.exists():
        target.rename(old)
    staging.rename(target)
    shutil.rmtree(old, ignore_errors=True)
    print(f"copied {len(files)} files from {source.relative_to(REPO_ROOT)} (as of "
          f"{meta['preview']['as_of']}) to {target.relative_to(REPO_ROOT)}")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
