"""The warehouse runner: config flattening (pure, no data needed) and determinism (slow)."""

import hashlib
from datetime import date

import duckdb
import pytest

from ingest import build_warehouse as bw


def test_session_dates_flatten_dates_and_datetimes():
    calendar = {
        "sessions": {
            "20271": {
                "dates": {
                    "day_1": {"date": date(2027, 1, 13), "status": "official"},
                    "prefiling_ends": {
                        "datetime": "2027-01-13T10:00:00-05:00",
                        "status": "official",
                    },
                }
            }
        }
    }
    rows = bw.session_date_rows(calendar)
    assert rows == [
        {
            "session_code": "20271",
            "date_name": "day_1",
            "date_value": date(2027, 1, 13),
            "date_status": "official",
        },
        {
            "session_code": "20271",
            "date_name": "prefiling_ends",
            "date_value": date(2027, 1, 13),
            "date_status": "official",
        },
    ]


def test_session_date_without_a_date_is_a_config_error():
    with pytest.raises(bw.ConfigError):
        bw.session_date_rows({"sessions": {"20271": {"dates": {"day_1": {"status": "verify"}}}}})


def test_excluded_bills_flatten_with_reason():
    rows = bw.excluded_bill_rows({"budget_bills": {"20251": ["HB1600", "SB800"], "20271": []}})
    assert rows == [
        {"session_code": "20251", "bill_number": "HB1600", "reason": "budget_bill"},
        {"session_code": "20251", "bill_number": "SB800", "reason": "budget_bill"},
    ]


def test_config_parquet_is_written_atomically_and_completely(tmp_path):
    counts = bw.write_config_parquet(tmp_path)
    assert counts["sessions"] >= 12 and counts["session_dates"] > counts["sessions"]
    assert not list(tmp_path.glob(".*.tmp"))
    n = duckdb.sql(f"SELECT count(*) FROM '{tmp_path / 'sessions.parquet'}'").fetchall()[0][0]
    assert n == counts["sessions"]


def _table_digests() -> dict[str, str]:
    con = duckdb.connect(str(bw.DB_PATH), read_only=True)
    try:
        out = {}
        for name in (
            "fact_bill_event",
            "dim_bill",
            "dim_session",
            "label_bill_outcome",
            "label_stage_timeline",
        ):
            rows = con.execute(f"SELECT * FROM {name} ORDER BY ALL").fetchall()
            out[name] = hashlib.sha256(repr(rows).encode()).hexdigest()
        return out
    finally:
        con.close()


@pytest.mark.slow
def test_warehouse_builds_identically_twice():
    """Determinism (D-38): the same bronze gives the same tables, row for row."""
    if not (bw.REPO_ROOT / "data" / "warehouse" / "bronze").exists():
        pytest.skip("no bronze archive on this machine")
    assert bw.main([]) == 0
    first = _table_digests()
    assert bw.main([]) == 0
    assert _table_digests() == first


def test_variant_build_refuses_the_training_warehouse(monkeypatch):
    """Overlap and replay builds write elsewhere; the training warehouse is never a variant,
    whether its path is given absolute or relative to the repo root."""
    with pytest.raises(ValueError, match="training warehouse"):
        bw.build_variant(bw.DB_PATH, {"asof_date": "2025-02-04"})
    monkeypatch.chdir(bw.REPO_ROOT)
    with pytest.raises(ValueError, match="training warehouse"):
        bw.build_variant(bw.DB_PATH.relative_to(bw.REPO_ROOT), {})


def test_training_warehouse_cannot_be_built_with_variant_vars():
    for dbt_vars in ({"asof_date": "2025-02-04"}, {"overlap_source": "legiscan"},
                     {"inject_canary": True}):  # fmt: skip
        with pytest.raises(ValueError, match="training warehouse"):
            bw.run_dbt("run", "feat_bill_day", dbt_vars=dbt_vars)
