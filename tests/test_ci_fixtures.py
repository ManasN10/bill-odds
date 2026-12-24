"""The CI stand-ins for private data: the empty bronze layer and the synthetic website tree.

Both exist so CI can check the SQL and the site without LIS data (invariant 6). These tests keep
them honest: the empty layer has the real bronze columns, never overwrites real files, and the
synthetic tree is valid, varied, and marked as a preview (so it can never be published).
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from scripts import ci_empty_bronze as ceb
from scripts import ci_web_fixture as cwf

REPO = Path(__file__).resolve().parents[1]


def test_empty_bronze_has_every_table_and_no_rows(tmp_path):
    n = ceb.write_empty(tmp_path)
    tables = json.loads(ceb.SCHEMA.read_text())
    assert n == len(tables) > 20
    for name, columns in tables.items():
        rel = duckdb.sql(
            f"SELECT * FROM read_parquet('{tmp_path}/{name}/*/*.parquet', hive_partitioning=true)"
        )
        assert rel.fetchall() == []
        assert set(rel.columns) == {c for c, _ in columns}


def test_empty_bronze_refuses_to_write_beside_real_files(tmp_path):
    real = tmp_path / "bills" / "session_code=20261" / "part.parquet"
    real.parent.mkdir(parents=True)
    real.write_bytes(b"real")
    with pytest.raises(SystemExit, match="real bronze"):
        ceb.write_empty(tmp_path)
    assert real.read_bytes() == b"real"


def test_ci_bronze_schema_matches_the_local_bronze_layer(tmp_path):
    """After a bronze schema change, the CI copy must be refreshed (--refresh), or CI would
    build the SQL against columns that no longer exist."""
    if not any(ceb.BRONZE.glob("*/*/*.parquet")) or all(
        p.parent.name == ceb.PARTITION for p in ceb.BRONZE.glob("*/*/*.parquet")
    ):
        pytest.skip("no real bronze layer on this machine")
    fresh = ceb.refresh(schema=tmp_path / "schema.json")
    assert fresh == json.loads(ceb.SCHEMA.read_text()), "run scripts/ci_empty_bronze.py --refresh"


def test_synthetic_web_tree_is_a_valid_preview_with_every_bill_state(tmp_path):
    payloads = cwf.build()
    meta = payloads["meta.json"]
    assert meta.preview is not None and "not live yet" in meta.preview.note
    assert meta.model_version == "synthetic"
    states = {b.status for b in payloads["bills/index.json"].bills}
    assert states == {"open", "awaiting_record", "enacted", "failed", "incorporated", "continued"}
    out = tmp_path / "data"
    cwf.main(["--out", str(out)])  # validates every file against the committed schemas
    assert (out / meta.download.path).exists()


def test_synthetic_web_tree_is_deterministic():
    a = {k: v.model_dump_json() for k, v in cwf.build().items()}
    b = {k: v.model_dump_json() for k, v in cwf.build().items()}
    assert a == b
