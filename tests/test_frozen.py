"""The frozen model (D-18, D-60): the freeze refuses what would make it unreproducible, loading
refuses a changed file or package, and the cross-machine parity check fails on a real
difference while passing rounding noise.

The fast tests use a stand-in chain; the slow test freezes the real model into data/_local
(never model/artifacts/frozen/) and checks that it reproduces.
"""

from __future__ import annotations

import datetime as dt
import json
import pickle
from pathlib import Path

import numpy as np
import polars as pl
import pytest

from model import frozen

REPO = Path(__file__).resolve().parents[1]


class FakeChain:
    """Picklable stand-in: p = sigmoid(0.01 * x) per stage."""

    def __init__(self, shift: float = 0.0):
        self.shift = shift


def fake_score(chain, rows):
    x = rows["x"].to_numpy().astype(float)
    p = 1 / (1 + np.exp(-0.01 * x)) + chain.shift
    return {"p1": p, "p2": p, "p3": p, "p4": p, "p_law": p**4}


@pytest.fixture
def fake(monkeypatch, tmp_path):
    frame = pl.DataFrame(
        {
            "bill_key": [f"20261:HB{i}" for i in range(50)],
            "session_year": [2026] * 50,
            "snapshot_date": [dt.date(2026, 2, 1)] * 50,
            "x": list(range(50)),
            "enacted": [0] * 50,
        }
    )
    monkeypatch.setattr(
        frozen,
        "final_fold",
        lambda: type("F", (), {"target_year": 2027, "train_years": tuple(range(2016, 2027))})(),
    )
    monkeypatch.setattr(frozen, "production_frame", lambda con: frame)
    monkeypatch.setattr(frozen, "score_rows", fake_score)
    monkeypatch.setattr(frozen, "_git", lambda *a: "" if a[0] == "status" else "abc123")
    monkeypatch.setattr("model.train.data_fingerprint", lambda f: {"rows": f.height})
    return lambda out, **kw: frozen.freeze(out, "v1.0.0", None, fit=lambda *a: FakeChain(), **kw)


def test_freeze_writes_chain_reference_and_hashed_manifest(fake, tmp_path):
    out = fake(tmp_path / "v1.0.0")
    m = json.loads((out / "manifest.json").read_text())
    assert m["model_version"] == "v1.0.0" and m["git_sha"] == "abc123" and not m["git_dirty"]
    assert m["fold"]["train_years"][-1] == 2026 and m["parity"]["tolerance"] == 1e-9
    assert m["files"]["chain.pkl"] == frozen.sha256(out / "chain.pkl")
    ref = pl.read_parquet(out / "reference.parquet")
    assert "enacted" not in ref.columns and "ref_p_law" in ref.columns  # no labels shipped
    assert not (tmp_path / "v1.0.0.tmp").exists()


def test_a_frozen_version_is_never_rewritten(fake, tmp_path):
    fake(tmp_path / "v1.0.0")
    with pytest.raises(frozen.FrozenError, match="never changed"):
        fake(tmp_path / "v1.0.0")


def test_freeze_refuses_a_dirty_tree(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(frozen, "_git", lambda *a: " M model/train.py" if a[0] == "status" else "x")
    with pytest.raises(frozen.FrozenError, match="uncommitted"):
        fake(tmp_path / "v1.0.0")
    assert fake(tmp_path / "trial", allow_dirty=True).exists()  # a trial outside the folder


def test_a_trial_freeze_can_never_write_into_the_frozen_folder(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(frozen, "FROZEN_ROOT", tmp_path / "frozen")
    with pytest.raises(frozen.FrozenError, match="outside model/artifacts/frozen"):
        fake(tmp_path / "frozen" / "v1.0.0", allow_dirty=True)
    assert not (tmp_path / "frozen").exists()


def test_freeze_refuses_a_bad_version_name(fake, tmp_path):
    with pytest.raises(frozen.FrozenError, match="vMAJOR"):
        frozen.freeze(tmp_path / "x", "1.0", None, fit=lambda *a: FakeChain())


def test_freeze_needs_the_one_time_test_logged(monkeypatch):
    from model import splits

    real = splits.load_splits()
    monkeypatch.setattr(
        splits,
        "load_splits",
        lambda *a: real.__class__(**{**real.__dict__, "test_run_logged": False}),
    )
    with pytest.raises(frozen.FrozenError, match="not logged"):
        frozen.final_fold()


def test_load_refuses_a_changed_file(fake, tmp_path):
    out = fake(tmp_path / "v1.0.0")
    (out / "chain.pkl").write_bytes(pickle.dumps(FakeChain(shift=0.1)))
    with pytest.raises(frozen.FrozenError, match="does not match its SHA-256"):
        frozen.load(out)


def test_load_refuses_other_package_versions(fake, tmp_path, monkeypatch):
    out = fake(tmp_path / "v1.0.0")
    real = frozen.package_versions()
    monkeypatch.setattr(frozen, "package_versions", lambda: {**real, "lightgbm": "9.9.9"})
    with pytest.raises(frozen.FrozenError, match="lightgbm"):
        frozen.load(out)


def test_load_refuses_a_folder_without_a_manifest(tmp_path):
    with pytest.raises(frozen.FrozenError, match="no manifest"):
        frozen.load(tmp_path)


def test_parity_passes_rounding_noise_and_fails_a_real_difference(fake, tmp_path):
    out = fake(tmp_path / "v1.0.0")
    assert frozen.verify_parity(out, score=fake_score)["max_abs_diff"]["p_law"] == 0.0

    def noisy(chain, rows):
        return {k: v + 1e-13 for k, v in fake_score(chain, rows).items()}

    assert frozen.verify_parity(out, score=noisy)["max_abs_diff"]["p1"] < 1e-12

    def off(chain, rows):
        return {k: v + 1e-6 for k, v in fake_score(chain, rows).items()}

    with pytest.raises(frozen.FrozenError, match="does not reproduce"):
        frozen.verify_parity(out, score=off)


def test_no_version_configured_is_refused():
    with pytest.raises(frozen.FrozenError, match="no frozen model version"):
        frozen.folder(None)


def test_train_accepts_the_final_flag(monkeypatch, tmp_path):
    from model import train

    seen = {}
    monkeypatch.setattr(
        frozen,
        "freeze",
        lambda out, v, con, allow_dirty: seen.update(out=out, v=v, dirty=allow_dirty) or out,
    )
    monkeypatch.setattr(frozen, "verify_parity", lambda out: {"ok": True})
    monkeypatch.setattr(train, "DB_PATH", tmp_path / "w.duckdb")
    import duckdb

    duckdb.connect(str(tmp_path / "w.duckdb")).close()
    assert train.main(["--final", "--version", "v1.0.0", "--out", str(tmp_path / "o")]) == 0
    assert seen == {"out": tmp_path / "o", "v": "v1.0.0", "dirty": False}


@pytest.mark.slow
def test_real_freeze_reproduces_into_data_local(warehouse):
    """The real chain, fitted on 2016-2026 and written under data/_local (never the frozen
    folder): the reference rows rescore identically on this machine."""
    pytest.importorskip("lightgbm")
    import shutil

    import duckdb

    from model.train import DB_PATH

    out = REPO / "data" / "_local" / "frozen_test" / "v0.0.1"
    if out.exists():
        shutil.rmtree(out)
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        frozen.freeze(out, "v0.0.1", con, allow_dirty=True)
        result = frozen.verify_parity(out)
        frozen.verify_data(out, con)
    assert result["rows"] == frozen.REFERENCE_ROWS
    assert max(result["max_abs_diff"].values()) <= frozen.PARITY_TOLERANCE


def test_training_fingerprint_ignores_row_order_and_float_noise_but_not_real_changes():
    """Mac and Linux must agree on it (D-60): row order and last-bit float differences from
    summing in another order leave it unchanged; a change in the 6th decimal does not."""
    import polars as pl

    base = pl.DataFrame(
        {
            "bill_key": ["a", "b", "c"],
            "x": [0.1, 0.25, 1 / 3],
            "n": [1, 2, 3],
            "z": [0.0, 0.5, None],
        }
    )
    fp = frozen.training_fingerprint(base)
    shuffled = base[[2, 0, 1]]
    noisy = base.with_columns(pl.col("x") + 1e-13, pl.col("z") - 1e-17)
    assert frozen.training_fingerprint(shuffled) == fp
    assert frozen.training_fingerprint(noisy) == fp  # incl. 0.0 - 1e-17 printing as -0
    changed = base.with_columns(pl.col("x") + 1e-6)
    assert frozen.training_fingerprint(changed) != fp
    assert fp["rows"] == 3 and fp["float_decimals"] == 9
