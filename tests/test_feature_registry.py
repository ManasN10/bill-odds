"""The feature registry, the forbidden-column list and feat_bill_day agree (invariant 1, D-29).

The pure checks read only the two YAML files. The warehouse checks compare them with the built
tables and skip when no warehouse exists (a fresh clone has no raw data, invariant 6).
"""

import re
from collections import Counter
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


def derived_features() -> list[str]:
    return [f["name"] for f in REGISTRY["features"] if f["status"] == "derived"]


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
        assert f["status"] in ("active", "derived", "excluded"), f["name"]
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


def test_derived_features_are_functions_of_active_features_by_a_named_function():
    # A derived feature is as point-in-time as its inputs only if every input is active (a
    # feat_bill_day column checked by the leakage tests) and one function computes it.
    from model import matrix as mx

    active = set(active_features())
    for f in REGISTRY["features"]:
        if f["status"] != "derived":
            continue
        assert f.get("derived_from"), f"{f['name']}: no inputs listed"
        assert set(f["derived_from"]) <= active, f"{f['name']}: an input is not active"
        module, func = f["computed_by"].split()
        assert module == "model/matrix.py" and hasattr(mx, func), f["name"]
        assert forbidden_hits([f["name"]]) == []
    # The expression reads exactly the inputs the registry lists, and nothing else.
    entry = next(f for f in REGISTRY["features"] if f["name"] == mx.CONGESTION)
    assert sorted(set(mx.congestion_expr().meta.root_names())) == sorted(entry["derived_from"])
    # The model's optional inputs are exactly the derived features.
    extra = {x.name for x in mx.active_features(congestion=True)} - active
    assert extra == set(derived_features()) == {mx.CONGESTION}


def test_an_unregistered_derived_feature_cannot_reach_a_model(tmp_path):
    from model import matrix as mx

    registry = {k: v for k, v in REGISTRY.items()}
    registry["features"] = [f for f in REGISTRY["features"] if f["status"] != "derived"]
    path = tmp_path / "registry.yaml"
    path.write_text(yaml.safe_dump(registry))
    mx.active_features(path)  # without the ratio: fine
    with pytest.raises(ValueError, match="not registered"):
        mx.active_features(path, congestion=True)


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
    assert set(cols) & set(derived_features()) == set()  # derived values are never stored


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


def test_gate_setting_matches_the_feature_layer(warehouse):
    # D-28, D-46, D-47: LegiScan sessions are in the spine exactly when the gate is open. The
    # gate opened when the 2023-2024 overlap check passed (reports/overlap_2023_2024.md).
    project = yaml.safe_load((REPO_ROOT / "sql" / "dbt_project.yml").read_text())
    gate_open = project["vars"]["include_legiscan_sessions"]
    n = warehouse.execute(
        "SELECT count(*) FROM spine_bill_day s JOIN dim_bill b USING (bill_key) "
        "WHERE b.source = 'legiscan'"
    ).fetchall()[0][0]
    assert (n > 0) == gate_open
    if gate_open:
        report = (REPO_ROOT / "reports" / "overlap_2023_2024.md").read_text()
        assert "**Result: PASS.**" in report


# Forbidden names that the spine and feature SQL may still mention, each for a reason that keeps
# the value out of the features, and how many times. Anything else forbidden in that SQL, or an
# allowed name used more often, fails the lint below. That catches what the column-name tests
# cannot: a forbidden column used inside an expression. Counting matters because the lint cannot
# tell which table a name comes from (table names sit inside ref('...'), a string literal), so a
# second use of an allowed name, from another table, must be looked at.
FORBIDDEN_IN_SQL_ALLOWED: dict[str, dict[str, tuple[int, str]]] = {
    "features/spine_bill_day.sql": {
        "data_through_date": (2, "bounds the spine: an open bill's last row is the last day"),
        "resolution_date": (2, "bounds the spine: the last row is the day before resolution"),
        "first_event_date": (2, "starts the spine: a bill's first row is when it was first seen"),
        "exit_date": (4, "only compared with d: 'has not left the committee by d'"),
        "terminal_class": (2, "only on events dated <= d: 'terminated, not yet reopened, by d'"),
        "reconvened_date": (2, "phase; equals the scheduled date on every day it matters (D-49)"),
        "source": (1, "the overlap gate filter (include_legiscan_sessions), not a value"),
        "schedule_revised_on": (1, "passed through to the calendar macro, read nowhere else"),
        "revised_adjournment_date": (1, "passed through to the calendar macro, read nowhere else"),
        "governor_action_deadline": (
            2,
            "the D-57 enrollment cut-off: passed through, then only compared with d (d >= it)",
        ),
        "special_session_adjournment": (
            2,
            "passed through, then only tested for NULL (is the special session's end known?), "
            "inside the D-57 cut-off test, on days after the governor's deadline",
        ),
    },
    "features/feat_bill_day.sql": {
        "source": (1, "the overlap gate filter, as in the spine"),
        "first_event_date": (2, "a patron's bill counts from when each bill was first seen (<= d)"),
        "exit_date": (6, "only compared with d, as in the spine"),
        "raw_text": (1, "the substitute flag, on events dated <= d (D-29: same wording)"),
        "terminal_class": (2, "prior rates: closed earlier sessions only"),
        "enacted": (3, "prior rates: labels of the two sessions before the row's session"),
        "is_killed": (3, "prior committee rates: earlier sessions only"),
        "is_no_vote_death": (3, "prior committee rates: earlier sessions only"),
        "resolution_date": (1, "the canary only, built when inject_canary is set (test_leakage)"),
        "days_until_resolution": (1, "the canary itself"),
        "patron_bills_later_sessions": (1, "the later-sessions canary itself"),
    },
    "../macros/calendar.sql": {
        "schedule_revised_on": (
            2,
            "the macro: switches to the revision from the day it was public",
        ),
        "revised_adjournment_date": (2, "the macro: the revised end, from schedule_revised_on"),
    },
}


def forbidden_uses(sql: str) -> Counter:
    """How many times each forbidden identifier occurs in SQL, without comments or literals."""
    sql = re.sub(r"--[^\n]*", "", sql)
    sql = re.sub(r"\{#.*?#\}", "", sql, flags=re.DOTALL)
    sql = re.sub(r"'[^']*'", "''", sql)
    words = re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", sql)
    hits = set(forbidden_hits(sorted(set(words))))
    return Counter(w for w in words if w in hits)


def lint_problems(sql: str, allowed: dict[str, tuple[int, str]]) -> list[str]:
    """Forbidden names not allowed, used more often than allowed, or allowed but gone."""
    uses = forbidden_uses(sql)
    problems = [f"{n} used {k}x, allowed {allowed[n][0] if n in allowed else 0}x"
                for n, k in sorted(uses.items()) if k > allowed.get(n, (0, ""))[0]]  # fmt: skip
    problems += [f"{n} allowed but unused (stale allowance)" for n in allowed if n not in uses]
    return problems


def test_feature_sql_uses_forbidden_columns_only_where_reviewed():
    for path, allowed in FORBIDDEN_IN_SQL_ALLOWED.items():
        sql = (REPO_ROOT / "sql" / "models" / path).read_text()
        assert lint_problems(sql, allowed) == [], path


def test_lint_flags_a_second_use_of_an_allowed_forbidden_name():
    """The lint can fail: one more `terminal_class` (say, from the label table) is caught."""
    path = "features/spine_bill_day.sql"
    sql = (REPO_ROOT / "sql" / "models" / path).read_text()
    leaky = sql + "\nSELECT o.terminal_class FROM label AS o"
    assert lint_problems(leaky, FORBIDDEN_IN_SQL_ALLOWED[path]) == [
        "terminal_class used 3x, allowed 2x"
    ]
    direct = sql + "\nSELECT ds.revised_adjournment_date FROM dim_session AS ds"
    assert lint_problems(direct, FORBIDDEN_IN_SQL_ALLOWED[path]) == [
        "revised_adjournment_date used 2x, allowed 1x"
    ]
