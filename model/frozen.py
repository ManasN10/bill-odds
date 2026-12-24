"""The frozen production model (v1.0.0 and later versions, D-18): freeze, load, verify.

    python -m model.train --final --version v1.0.0 [--out DIR]      # the freeze (the owner runs it)
    python -m model.frozen verify --version v1.0.0 [--data]         # hashes, versions, parity

**The freeze.** The staged model chosen in Phase 3 (`model/selected_config.json`) is refit on
every session 2016 through `production_train_through` (2026) and scores 2027. Refitting on 2026
is allowed only because the one-time test on 2026 has run and is logged (`test_run_logged`,
invariant 4); the freeze refuses otherwise. It refuses a dirty tree, so the artifact names the
exact commit that made it, and it never writes into a folder that exists: a frozen version is
never changed (D-18). The owner commits the folder with its hashes (owner, D-60).

**What a frozen folder holds.**
- `chain.pkl`: the fitted chain (`model.explain.Chain`: four stage models, calibrators "none");
- `reference.parquet`: a fixed sample of training rows (features only) with the probabilities
  this machine gave them at the freeze;
- `manifest.json`: version, commit, package versions, platform, the training data's fingerprint,
  and the SHA-256 of both files.

**Loading** checks every hash and refuses if a package that computes a number (LightGBM,
scikit-learn, NumPy, polars...) has another version than at the freeze: a pickle can load
across versions and still predict differently.

**Parity across machines.** The freeze ran on the owner's Mac (arm64); the pipeline runs on
Linux (x86-64). `verify` rescores the reference rows and compares with the freeze's numbers.
Tolerance: `PARITY_TOLERANCE` = 1e-9 on each probability, absolute. Why that number: with the
same inputs and the same library versions, the only differences left are floating-point rounding
in a different order (another CPU's vector instructions, another math library's exp and log),
which moves a probability by about 1e-15 to 1e-12 after a few hundred tree leaves and one
logistic transform. The site shows whole percentages and the snapshot stores six decimals
(1e-6), so 1e-9 is a thousand times finer than anything published, yet at least a thousand times
coarser than rounding noise. A real fault (a different library build, a tree split on a value
that rounds the other way, a feature computed differently) moves probabilities by 1e-4 or more
and fails at once. `verify --data` also rebuilds the training frame from this machine's
warehouse and compares its fingerprint with the freeze's, so the features themselves match. That
fingerprint (`training_fingerprint`) is built to be the same on both machines: each row is
written as text with floats at 9 decimals, hashed with SHA-256, and the row hashes are summed,
so neither row order nor the last bits of a float sum (which DuckDB may add up in another order
on another machine) can change it. The backtest cache's fingerprint (`train.data_fingerprint`, a
polars row hash) is not used here: polars does not promise that hash across platforms.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import logging
import pickle
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import polars as pl

REPO_ROOT = Path(__file__).resolve().parents[1]
FROZEN_ROOT = REPO_ROOT / "model" / "artifacts" / "frozen"
VERSION_RE = re.compile(r"^v\d+\.\d+\.\d+$")
PARITY_TOLERANCE = 1e-9
REFERENCE_ROWS = 2000
FILES = ("chain.pkl", "reference.parquet")
log = logging.getLogger("model.frozen")


class FrozenError(RuntimeError):
    """The frozen model is missing, changed, or does not reproduce: publishing stops."""


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git(*args: str) -> str:
    out = subprocess.run(["git", *args], capture_output=True, text=True, cwd=REPO_ROOT)
    return out.stdout.strip()


def final_fold():
    """Fit on every session through production_train_through; score the live session. Only
    after the one-time test is logged (invariant 4; model/splits.py refuses otherwise)."""
    from model.splits import TestSessionError, production_fold

    try:
        return production_fold()
    except TestSessionError as exc:
        raise FrozenError(str(exc)) from None


def production_frame(con) -> pl.DataFrame:
    """Every forecast row of the training sessions, with the congestion ratio, as the
    backtest built them (model.train.load_frame), now through 2026."""
    from model import matrix as mx
    from model import splits

    final_fold()  # refuses before any row is read
    feats = [f.name for f in mx.active_features()]
    return mx.add_congestion(splits.production_frame(con, feats))


def reference_rows(frame: pl.DataFrame, n: int = REFERENCE_ROWS) -> pl.DataFrame:
    """A fixed spread of rows from the last training session (every k-th row in key order),
    features only: no labels leave the warehouse in the artifact."""
    from model.splits import CHECKPOINT_FLAGS, LABEL_COLUMNS

    last = frame.filter(pl.col("session_year") == frame["session_year"].max())
    last = last.sort("bill_key", "snapshot_date")
    step = max(1, last.height // n)
    return last.gather_every(step).head(n).drop([*LABEL_COLUMNS, *CHECKPOINT_FLAGS], strict=False)


def score_rows(chain, rows: pl.DataFrame) -> dict[str, np.ndarray]:
    """p1..p4 and p_law per row, exactly as the live scorer computes them."""
    from model.score_live import headline, stage_probabilities

    out = {f"p{j}": p for j, p in stage_probabilities(chain, rows).items()}
    out["p_law"] = headline(chain, rows)
    return out


def package_versions() -> dict[str, str]:
    from model import evaluate as ev

    return ev.package_versions()


def freeze(
    out: Path,
    version: str,
    con,
    *,
    allow_dirty: bool = False,
    now: dt.datetime | None = None,
    fit=None,
) -> Path:
    """Fit the final chain and write the frozen folder `out` (it must not exist)."""
    from model import explain as ex
    from model import train as tr

    if not VERSION_RE.match(version):
        raise FrozenError(f"version {version!r} is not vMAJOR.MINOR.PATCH (D-18)")
    if out.exists():
        raise FrozenError(f"{out} exists: a frozen version is never changed (D-18)")
    dirty = _git("status", "--porcelain")
    inside = out.resolve().is_relative_to(FROZEN_ROOT.resolve())
    if allow_dirty and inside:
        raise FrozenError("--allow-dirty is for trial freezes outside model/artifacts/frozen/")
    if dirty and not allow_dirty:
        raise FrozenError(
            "the tree has uncommitted changes: commit first, so the artifact "
            "names the commit that made it"
        )
    fold = final_fold()
    frame = production_frame(con)
    selected = json.loads(tr.SELECTED.read_text())
    chain = (fit or ex.fit_chain)(frame, fold, selected)
    ref = reference_rows(frame)
    scores = score_rows(chain, ref)
    tmp = out.with_name(out.name + ".tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    (tmp / "chain.pkl").write_bytes(pickle.dumps(chain))
    ref.with_columns(**{f"ref_{k}": pl.Series(v) for k, v in scores.items()}).write_parquet(
        tmp / "reference.parquet"
    )
    now = now or dt.datetime.now(dt.UTC)
    manifest = {
        "model_version": version,
        "created_at_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": _git("rev-parse", "HEAD"),
        "git_dirty": bool(dirty),
        "selected_config_sha256": sha256(tr.SELECTED),
        "fold": {"target_year": fold.target_year, "train_years": list(fold.train_years)},
        "training_data": training_fingerprint(frame),
        "versions": package_versions(),
        "platform": {
            "system": platform.system(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "parity": {"tolerance": PARITY_TOLERANCE, "rows": ref.height},
        "files": {f: sha256(tmp / f) for f in FILES},
    }
    (tmp / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    tmp.rename(out)
    log.info("event=frozen version=%s out=%s rows=%d", version, out, ref.height)
    return out


def folder(version: str, root: Path = FROZEN_ROOT) -> Path:
    if not VERSION_RE.match(version or ""):
        raise FrozenError(f"no frozen model version configured ({version!r})")
    return root / version


def load(path: Path, *, check_versions: bool = True):
    """(chain, manifest) after checking every hash and the package versions."""
    man_path = path / "manifest.json"
    if not man_path.exists():
        raise FrozenError(f"{path} holds no frozen model (no manifest.json)")
    manifest = json.loads(man_path.read_text())
    for name in FILES:
        f = path / name
        if not f.exists() or sha256(f) != manifest["files"].get(name):
            raise FrozenError(f"{f} is missing or does not match its SHA-256 in the manifest")
    if check_versions:
        now = package_versions()
        diff = {k: (v, now.get(k)) for k, v in manifest["versions"].items() if now.get(k) != v}
        if diff:
            raise FrozenError(f"package versions differ from the freeze: {diff}")
    chain = pickle.loads((path / "chain.pkl").read_bytes())  # our own file, hash checked
    return chain, manifest


def verify_parity(path: Path, *, score=score_rows) -> dict:
    """Rescore the reference rows here; the largest difference must be within tolerance."""
    chain, manifest = load(path)
    ref = pl.read_parquet(path / "reference.parquet")
    expected = {
        c.removeprefix("ref_"): ref[c].to_numpy() for c in ref.columns if c.startswith("ref_")
    }
    rows = ref.drop([c for c in ref.columns if c.startswith("ref_")])
    got = score(chain, rows)
    tol = manifest["parity"]["tolerance"]
    worst = {
        k: float(np.nanmax(np.abs(np.asarray(got[k], float) - v))) for k, v in expected.items()
    }
    nan_mismatch = [k for k, v in expected.items() if (np.isnan(v) != np.isnan(got[k])).any()]
    then = manifest["platform"]
    result = {
        "rows": rows.height,
        "tolerance": tol,
        "max_abs_diff": worst,
        "platform": f"{platform.system()} {platform.machine()}",
        "frozen_on": f"{then['system']} {then['machine']}",
    }
    if nan_mismatch or max(worst.values()) > tol:
        raise FrozenError(
            f"the frozen model does not reproduce here: {result}, NaN mismatch in {nan_mismatch}"
        )
    return result


FINGERPRINT_DECIMALS = 9


def training_fingerprint(frame) -> dict:
    """A platform-stable fingerprint of the training frame (see the module docstring)."""
    import hashlib
    import re

    from model import train as tr

    frame = frame.drop(tr.EXTRA_COLUMNS, strict=False)
    cols = sorted(frame.columns)
    minus_zero = re.compile(r"(^|,)-(0\.0+)(?=,|$)")
    total = 0
    for chunk in frame.select(cols).iter_slices(200_000):
        text = chunk.write_csv(include_header=False, float_precision=FINGERPRINT_DECIMALS)
        for line in text.splitlines():
            line = minus_zero.sub(r"\1\2", line)  # -1e-17 and +1e-17 both print as 0
            total += int.from_bytes(hashlib.sha256(line.encode()).digest()[:16], "big")
    return {
        "rows": frame.height,
        "columns": cols,
        "row_sum_sha256_128": f"{total % 2**128:032x}",
        "float_decimals": FINGERPRINT_DECIMALS,
    }


def verify_data(path: Path, con) -> None:
    """This machine's training frame is the one the model was fitted on."""
    _, manifest = load(path)
    here = training_fingerprint(production_frame(con))
    if here != manifest["training_data"]:
        raise FrozenError(
            f"the training data here differs from the freeze's: {here} vs "
            f"{manifest['training_data']}"
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="model.frozen", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--version", required=True)
    v.add_argument("--root", type=Path, default=FROZEN_ROOT)
    v.add_argument("--data", action="store_true", help="also compare the training data")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    try:
        path = folder(args.version, args.root)
        result = verify_parity(path)
        log.info("event=parity_ok %s", json.dumps(result, sort_keys=True))
        if args.data:
            import duckdb

            from model.train import DB_PATH

            with duckdb.connect(str(DB_PATH), read_only=True) as con:
                verify_data(path, con)
            log.info("event=training_data_ok")
    except FrozenError as e:
        log.error("event=frozen_error error=%s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
