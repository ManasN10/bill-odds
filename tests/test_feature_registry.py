"""The feature registry, the forbidden-column list and feat_bill_day agree (invariant 1, D-29).

The pure checks read only the two YAML files. The warehouse checks compare them with the built
tables and skip when no warehouse exists (a fresh clone has no raw data, invariant 6).
"""

import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
REGISTRY = yaml.safe_load((REPO_ROOT / "model" / "feature_registry.yaml").read_text())
FORBIDDEN = yaml.safe_load((REPO_ROOT / "model" / "forbidden_columns.yaml").read_text())

REQUIRED_FIELDS = {
    "name",
    "type",
    "definition",
    "source_tables",
    "as_of_rule",
    "parity",
    "source_fields",
    "sessions",
    "status",
    "leakage_notes",
}
SOURCES = {"legiscan", "lis_legacy", "lis_blob"}
ERAS = ("legiscan", "lis_legacy", "lis_blob")


def active_features() -> list[str]:
    return [f["name"] for f in REGISTRY["features"] if f["status"] == "active"]


def excluded_features() -> list[str]:
    return [f["name"] for f in REGISTRY["features"] if f["status"] == "excluded"]


def forbidden_hits(names: list[str]) -> list[str]:
    exact = {c.lower() for group in FORBIDDEN["exact"].values() for c in group}
    patterns = [re.compile(p, re.IGNORECASE) for p in FORBIDDEN["patterns"]]
    return [n for n in names if n.lower() in exact or any(p.fullmatch(n) for p in patterns)]


# ------------------------------------------------------------------ registry alone


def test_every_entry_has_the_required_fields():
    for f in REGISTRY["features"]:
        missing = REQUIRED_FIELDS - f.keys()
        assert not missing, f"{f.get('name')}: missing {sorted(missing)}"
        assert f["status"] in ("active", "excluded"), f["name"]
        assert f["type"] in ("int", "float", "bool", "category"), f["name"]
        assert set(f["source_fields"]) == SOURCES, f"{f['name']}: source_fields per source"


def test_names_are_unique():
    names = [f["name"] for f in REGISTRY["features"]]
    assert len(names) == len(set(names))


def test_every_excluded_feature_says_why():
    for f in REGISTRY["features"]:
        if f["status"] == "excluded":
            assert f.get("reason", "").strip(), f"{f['name']}: excluded without a reason"


def test_active_features_have_a_source_in_every_era():
    # D-29: an active feature is computable from LegiScan, LIS legacy and the LIS blob alike.
    for f in REGISTRY["features"]:
        if f["status"] == "active":
            for src, fields in f["source_fields"].items():
                assert fields and not str(fields).lower().startswith("none"), (
                    f"{f['name']}: no {src} source but status active"
                )


def test_no_active_feature_is_forbidden():
    assert forbidden_hits(active_features()) == []


def test_the_canary_name_is_forbidden():
    # The leakage-test canary feature must be caught by this list, or the canary proves nothing.
    assert forbidden_hits(["days_until_resolution", "label_enacted", "Last_house_action"]) == [
        "days_until_resolution",
        "label_enacted",
        "Last_house_action",
    ]


def test_hindsight_columns_of_stays_votes_and_bills_are_forbidden():
    # D-46 leakage audit: these columns are whole-history or era markers in the models that
    # feat_bill_day reads, so a feature with one of these names would carry them through.
    names = [
        "exit_date",
        "exit_kind",
        "is_last_stay",
        "is_killed_in_subcommittee",
        "vote_id",
        "roll_source",
        "first_event_date",
        "chief_patron_lis_id",
        "reconvened_date",
        "governor_action_deadline",
        "patron_prior_bills",
    ]
    assert forbidden_hits(names) == names


def test_source_columns_flagged_by_the_correction_audit_are_forbidden():
    # D-44: the eight corrected 2021 bills are all enacted, so their source must never be seen.
    assert forbidden_hits(["source", "source_era", "source_session_code"]) == [
        "source",
        "source_era",
        "source_session_code",
    ]


# ------------------------------------------------------------------ against the warehouse


def feature_columns(warehouse) -> list[str]:
    rows = warehouse.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'feat_bill_day' ORDER BY ordinal_position"
    ).fetchall()
    return [r[0] for r in rows]


def test_feature_table_columns_equal_the_active_registry(warehouse):
    cols = feature_columns(warehouse)
    keys = REGISTRY["keys"]
    assert cols[: len(keys)] == keys
    assert sorted(cols[len(keys) :]) == sorted(active_features())


def test_no_feature_table_column_is_forbidden_or_excluded(warehouse):
    cols = feature_columns(warehouse)
    assert forbidden_hits(cols) == []
    assert set(cols) & set(excluded_features()) == set()


# Column names that mark where a value came from: provenance and fetch columns, source ids,
# source wording, and the matched-roll-call columns whose blanks mark the era (D-29, D-44).
SOURCE_COLUMN = re.compile(
    r"source|source_.*|.*_source|.*_era|is_provisional|first_seen_utc|.*_refid|matched_pattern"
    r"|raw_text|normalized_text|lis_.*|legiscan_.*|.*_lis_id|.*people_id|member_id|roll_.*"
    r"|vote_id.*|[dr]_(yea|nay)|is_party_line|n_members_unmatched",
    re.IGNORECASE,
)


def feature_input_tables() -> set[str]:
    """Every warehouse table the spine or the features read, from the SQL and the registry."""
    tables: set[str] = set()
    for name in ("feat_bill_day", "spine_bill_day"):
        sql = (REPO_ROOT / "sql" / "models" / "features" / f"{name}.sql").read_text()
        tables |= set(re.findall(r"ref\('([a-z_]+)'\)", sql))
    for f in REGISTRY["features"]:
        if f["status"] == "active":
            tables |= set(f["source_tables"])
    return tables - {"spine_bill_day", "feat_bill_day"}


def test_every_source_column_of_a_feature_input_is_forbidden(warehouse):
    # A source or era column in any table a feature reads could reach a feature by a careless
    # join; listing it here makes the column-name tests catch that.
    unlisted = []
    for table in sorted(feature_input_tables()):
        rows = warehouse.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?", [table]
        ).fetchall()
        assert rows, f"{table} not in the warehouse"
        source_cols = [r[0] for r in rows if SOURCE_COLUMN.fullmatch(r[0])]
        unlisted += [f"{table}.{c}" for c in source_cols if not forbidden_hits([c])]
    assert unlisted == []


def test_counted_event_types_occur_in_every_era(warehouse):
    # D-46: event counts use only event types every source writes; one missing from an era would
    # make the count reveal the era.
    rows = warehouse.execute(
        "SELECT event_type, list(DISTINCT source_era) FROM fact_bill_event "
        "WHERE session_code < (SELECT max(session_code) FROM dim_session) GROUP BY event_type"
    ).fetchall()
    eras = {t: set(e) for t, e in rows}
    for t in REGISTRY["counted_event_types"]:
        assert set(ERAS) <= eras.get(t, set()), f"{t} missing from {set(ERAS) - eras.get(t, set())}"


def test_counted_event_types_match_the_sql():
    sql = (REPO_ROOT / "sql" / "models" / "features" / "feat_bill_day.sql").read_text()
    block = sql.split("count(*) FILTER (WHERE e.event_type IN (", 1)[1].split("))", 1)[0]
    in_sql = re.findall(r"'([a-z_]+)'", block)
    assert sorted(in_sql) == sorted(REGISTRY["counted_event_types"])


def test_spine_stops_before_resolution(warehouse):
    n = warehouse.execute(
        "SELECT count(*) FROM spine_bill_day s JOIN label_bill_outcome o USING (bill_key) "
        "WHERE s.snapshot_date >= o.resolution_date"
    ).fetchall()[0][0]
    assert n == 0


def test_gate_keeps_legiscan_sessions_out_of_the_feature_layer(warehouse):
    # D-28, D-46: until the overlap check passes, no LegiScan session has spine rows.
    n = warehouse.execute(
        "SELECT count(*) FROM spine_bill_day s JOIN dim_bill b USING (bill_key) "
        "WHERE b.source = 'legiscan'"
    ).fetchall()[0][0]
    if (
        (REPO_ROOT / "sql" / "dbt_project.yml")
        .read_text()
        .count("include_legiscan_sessions: false")
    ):
        assert n == 0
    else:
        pytest.skip("gate open: LegiScan sessions are in the spine")
