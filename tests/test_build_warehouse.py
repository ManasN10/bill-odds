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
    """A SHA-256 of every table and view the build makes (models and seeds): its column names
    and types, then all its rows in a total order. Equal digests mean identical tables."""
    con = duckdb.connect(str(bw.DB_PATH), read_only=True)
    try:
        names = [
            r[0]
            for r in con.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'main' ORDER BY table_name"
            ).fetchall()
        ]
        out = {}
        for name in names:
            columns = con.execute(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = 'main' AND table_name = ? ORDER BY ordinal_position",
                [name],
            ).fetchall()
            rows = con.execute(f'SELECT * FROM "{name}" ORDER BY ALL').fetchall()
            out[name] = hashlib.sha256(repr((columns, rows)).encode()).hexdigest()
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
    # every model, features and marts included, not a sample (D-53)
    assert {
        "feat_bill_day",
        "label_bill_outcome",
        "mart_committee_bi",
        "mart_topic_velocity",
    } <= set(first)
    assert bw.main([]) == 0
    second = _table_digests()
    changed = sorted(
        name for name in first.keys() | second.keys() if first.get(name) != second.get(name)
    )
    assert not changed, changed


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
