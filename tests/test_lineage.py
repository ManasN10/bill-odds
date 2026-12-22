"""Column lineage: what can reach a feature's value (invariant 1, D-53).

The feature SQL is long and passes through many models and renames, so reading it is not a
reliable way to know what a feature depends on. This test asks the SQL itself. It compiles the
dbt project, then, for every column of feat_bill_day, walks back through each model with
sqlglot's column lineage, and compares two things with the reviewed lists in
model/allowed_source_columns.yaml:

1. Raw columns: the bronze, config and seed columns behind any feature, each with the model
   that reads it. A LIS status flag renamed by an alias three models upstream fails here.
2. Label columns: the columns of the label models (hindsight by design) on each feature's value
   path, with the model that reads them and the exact features they reach. The spine may end a
   bill's rows at its resolution date, and the prior rates may read earlier sessions' labels;
   any other use, such as a feature computed from the current bill's own label, fails here
   even though its raw columns are all allowed.

What lineage sees: the columns inside a selected expression, including a window's own PARTITION
BY and ORDER BY. What it does not see: columns used only in a JOIN or ASOF condition, a WHERE,
HAVING or QUALIFY filter, a GROUP BY, an IN subquery or a named WINDOW clause. Those shape which
rows exist without appearing in any value. Example: the current title decides dim_bill.is_in_scope
(budget bills), which filters the rows that patron_bills_this_session and
committee_backlog_as_of_d count. The as-of replay tests in tests/test_leakage.py cover those paths.

A second limit: a lineage leaf that sqlglot cannot tie to a table would drop that branch
silently (a column missing from the schema becomes a placeholder). Today every such leaf is a
constant ('H', CAST(NULL AS DATE)) or a row count (count(*)), and
test_unresolved_leaves_hold_no_column fails if a leaf ever names a column.

The SQL is compiled fresh for each run (dbt compile against an empty scratch database, about 5
seconds), so the test never reads stale SQL. Column types come from the local warehouse, so it
skips where there is none, as in CI. The YAML is maintained by hand: when the test fails it
prints each new column with the features it reaches; review it, then add an entry with its reason.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from functools import cache
from pathlib import Path

import duckdb
import pytest
import yaml
from sqlglot import exp
from sqlglot.lineage import lineage

REPO_ROOT = Path(__file__).resolve().parents[1]
PROJECT_DIR = REPO_ROOT / "sql"
WAREHOUSE_DIR = REPO_ROOT / "data" / "warehouse"
DB_PATH = WAREHOUSE_DIR / "bill_odds.duckdb"
ALLOWED = REPO_ROOT / "model" / "allowed_source_columns.yaml"
FORBIDDEN = REPO_ROOT / "model" / "forbidden_columns.yaml"
FEATURE_TABLE = "feat_bill_day"
LABEL_MODELS = frozenset({"label_bill_outcome", "label_committee_fate", "label_stage_timeline"})
# The only model allowed to read the Bills.csv last-action fields (D-36).
LAST_ACTION_READER = "stg_lis_provisional_events"
# Forbidden-name groups that apply to raw columns (model/forbidden_columns.yaml).
CURRENT_STATE_GROUPS = (
    "lis_status_flags",
    "legiscan_current_state",
    "current_text",
    "lis_raw_current_text",
)

# sources.yml reads bronze and config Parquet with read_parquet('data/warehouse/<kind>/<name>...');
# each becomes a plain table name, bronze_<name> or config_<name>, that lineage can stop at.
READ_PARQUET = re.compile(
    r"read_parquet\('data/warehouse/(bronze|config)/(\w+?)(?:\.parquet|/)[^)]*\)"
)
# Compiled refs look like "bill_odds"."main"."dim_bill"; lineage wants the bare name.
RELATION = re.compile(r'"\w+"\."main"\."(\w+)"')

Pair = tuple[str, str]  # (source, column), e.g. ("bronze.bills", "bill_id")
Walk = dict[str, dict[Pair, set[str]]]  # feature -> {(source, column): reading models}


def compile_models(work_dir: Path) -> Path:
    """Compile the dbt project into `work_dir` and return its manifest.

    dbt connects to a database even to compile, so it gets an empty scratch file: the test never
    opens (or locks) the warehouse for writing.
    """
    dbt = Path(sys.executable).with_name("dbt")
    env = {
        **os.environ,
        "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
        "DBT_USE_COLORS": "false",
        "BILL_ODDS_DB_PATH": str(work_dir / "compile.duckdb"),
    }
    args = [str(dbt), "compile", "--project-dir", str(PROJECT_DIR), "--profiles-dir",
            str(PROJECT_DIR), "--target-path", str(work_dir / "target"), "--log-path",
            str(work_dir / "logs"), "--quiet"]  # fmt: skip
    result = subprocess.run(args, cwd=REPO_ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, f"dbt compile failed:\n{result.stdout}\n{result.stderr}"
    return work_dir / "target" / "manifest.json"


def load_models(manifest_path: Path) -> dict[str, str]:
    """Compiled SQL per dbt model, with relations and Parquet reads reduced to plain names."""
    manifest = json.loads(manifest_path.read_text())
    models = {}
    for node in manifest["nodes"].values():
        if node["resource_type"] == "model":
            sql = RELATION.sub(r"\1", node["compiled_code"])
            models[node["name"]] = READ_PARQUET.sub(r"\1_\2", sql)
    return models


def load_schema(db_path: Path = DB_PATH) -> dict[str, dict[str, str]]:
    """Column types of every warehouse table and view, bronze table and config table.

    sqlglot needs them to expand SELECT * and to know which table an unqualified column
    belongs to.
    """
    schema: dict[str, dict[str, str]] = defaultdict(dict)
    with duckdb.connect(str(db_path), read_only=True) as con:
        rows = con.execute(
            "SELECT table_name, column_name, data_type FROM information_schema.columns"
        ).fetchall()
        for table, column, dtype in rows:
            schema[table][column] = dtype
        parquet = {
            f"bronze_{d.name}": f"{d}/*/*.parquet"
            for d in sorted((WAREHOUSE_DIR / "bronze").iterdir())
            if d.is_dir()
        }
        parquet |= {
            f"config_{f.stem}": str(f) for f in sorted((WAREHOUSE_DIR / "config").glob("*.parquet"))
        }
        for name, path in parquet.items():
            described = con.execute(
                f"DESCRIBE SELECT * FROM read_parquet('{path}', union_by_name=true, "
                "hive_partitioning=true, hive_types_autocast=false)"
            ).fetchall()
            schema[name] = {r[0]: r[1] for r in described}
    return dict(schema)


def source_name(table: str) -> str:
    """bronze_bills -> bronze.bills, config_sessions -> config.sessions, a seed -> seed.<name>."""
    for kind in ("bronze", "config"):
        if table.startswith(kind + "_"):
            return f"{kind}.{table[len(kind) + 1 :]}"
    return f"seed.{table}"


def walk(
    models: dict[str, str],
    schema: dict[str, dict[str, str]],
    table: str = FEATURE_TABLE,
    stop_at: frozenset[str] = frozenset(),
    unresolved: list[str] | None = None,
) -> Walk:
    """For each column of `table`: what its value derives from, each with the reading models.

    `parents` asks sqlglot for one model column's direct inputs; `trace` follows them through
    other models until it reaches something that is not a model (a bronze or config table, or a
    seed, named by `source_name`) or a model in `stop_at` (named as itself). Results are cached
    per (model, column), since most features share upstream columns. A leaf that is not a table
    but names a column is appended to `unresolved`, if given.
    """
    direct: dict[tuple[str, str], set[tuple[str, str]]] = {}

    def parents(model: str, column: str) -> set[tuple[str, str]]:
        if (model, column) not in direct:
            tree = lineage(column, models[model], schema=schema, dialect="duckdb")
            leaves = [node for node in tree.walk() if not node.downstream]
            direct[model, column] = {
                (node.source.name, node.name.split(".")[-1].strip('"'))
                for node in leaves
                if isinstance(node.source, exp.Table)
            }
            if unresolved is not None:
                # sqlglot turns a column it cannot place in any table into a Placeholder leaf
                unresolved.extend(
                    f"{model}.{column}: {node.name}"
                    for node in leaves
                    if not isinstance(node.source, exp.Table)
                    and (
                        isinstance(node.expression, exp.Placeholder)
                        or any(node.expression.find_all(exp.Column))
                    )
                )
        return direct[model, column]

    def trace(model: str, column: str, seen: set, found: dict[Pair, set[str]]) -> None:
        if (model, column) in seen:
            return
        seen.add((model, column))
        for parent, parent_column in parents(model, column):
            if parent in stop_at:
                found.setdefault((parent, parent_column), set()).add(model)
            elif parent in models:
                trace(parent, parent_column, seen, found)
            else:
                found.setdefault((source_name(parent), parent_column), set()).add(model)

    out = {}
    for column in schema[table]:
        found: dict[Pair, set[str]] = {}
        trace(table, column, set(), found)
        out[column] = found
    return out


def merge(per_feature: Walk) -> dict[Pair, set[str]]:
    """All pairs behind the table, each with the union of its reading models."""
    merged: dict[Pair, set[str]] = defaultdict(set)
    for found in per_feature.values():
        for pair, readers in found.items():
            merged[pair] |= readers
    return dict(merged)


LabelUse = tuple[str, str, str]  # (label model, column, model that reads it)


def label_uses(per_feature: Walk) -> dict[LabelUse, set[str]]:
    """Each label column on a value path, by reading model, with the features it reaches."""
    out: dict[LabelUse, set[str]] = defaultdict(set)
    for feature, found in per_feature.items():
        for (source, column), readers in found.items():
            if source in LABEL_MODELS:
                for reader in readers:
                    out[source, column, reader].add(feature)
    return dict(out)


@cache
def _inputs() -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    if not (DB_PATH.exists() and (WAREHOUSE_DIR / "bronze").exists()):
        pytest.skip("no warehouse build: run `uv run python -m ingest.build_warehouse` first")
    with tempfile.TemporaryDirectory() as work_dir:
        models = load_models(compile_models(Path(work_dir)))
    return models, load_schema()


@cache
def _walks() -> tuple[Walk, tuple[str, ...], Walk]:
    """The raw walk (with its unresolved leaves) and the walk that stops at label models."""
    models, schema = _inputs()
    unresolved: list[str] = []
    raw = walk(models, schema, unresolved=unresolved)
    labels = walk(models, schema, stop_at=LABEL_MODELS)
    return raw, tuple(unresolved), labels


def observed_sources() -> dict[Pair, set[str]]:
    return merge(_walks()[0])


def allowed() -> dict:
    return yaml.safe_load(ALLOWED.read_text())


def allowed_sources() -> dict[Pair, set[str]]:
    return {(e["source"], e["column"]): set(e["read_by"]) for e in allowed()["columns"]}


def allowed_label_uses() -> dict[LabelUse, set[str]]:
    return {
        (e["model"], e["column"], e["read_by"]): set(e["features"])
        for e in allowed()["label_columns"]
    }


def differences(
    observed: dict[Pair, set[str]], reviewed: dict[Pair, set[str]], per_feature: Walk | None = None
) -> list[str]:
    """New raw pairs (with the features they reach), changed readers, and stale entries."""

    def features_of(pair: Pair) -> list[str]:
        return sorted(f for f, found in (per_feature or {}).items() if pair in found)

    out = []
    for pair in sorted(set(observed) - set(reviewed)):
        out.append(f"new raw column {pair[0]}.{pair[1]} read by {sorted(observed[pair])} "
                   f"reaches {features_of(pair)}")  # fmt: skip
    for pair in sorted(set(observed) & set(reviewed)):
        if observed[pair] != reviewed[pair]:
            out.append(f"{pair[0]}.{pair[1]} now read by {sorted(observed[pair])}, "
                       f"reviewed {sorted(reviewed[pair])}")  # fmt: skip
    for pair in sorted(set(reviewed) - set(observed)):
        out.append(f"stale entry {pair[0]}.{pair[1]}: no feature reaches it now")
    return out


def label_differences(
    observed: dict[LabelUse, set[str]], reviewed: dict[LabelUse, set[str]]
) -> list[str]:
    """New label uses, label uses that reach different features, and stale entries."""
    out = []
    for use in sorted(set(observed) - set(reviewed)):
        out.append(f"new label use {use[0]}.{use[1]} read by {use[2]} "
                   f"reaches {sorted(observed[use])}")  # fmt: skip
    for use in sorted(set(observed) & set(reviewed)):
        if observed[use] != reviewed[use]:
            added, gone = observed[use] - reviewed[use], reviewed[use] - observed[use]
            out.append(f"label use {use[0]}.{use[1]} read by {use[2]} now also reaches "
                       f"{sorted(added)}, no longer {sorted(gone)}")  # fmt: skip
    for use in sorted(set(reviewed) - set(observed)):
        out.append(f"stale label entry {use[0]}.{use[1]} read by {use[2]}")
    return out


def forbidden_names() -> set[str]:
    """LIS status flags, LegiScan current-state fields and current titles and summaries."""
    exact = yaml.safe_load(FORBIDDEN.read_text())["exact"]
    return {name.lower() for g in CURRENT_STATE_GROUPS for name in exact[g]}


def test_feature_values_read_only_the_reviewed_raw_columns():
    raw = _walks()[0]
    found = differences(merge(raw), allowed_sources(), raw)
    assert not found, "\n".join(found)


def test_label_columns_reach_only_their_reviewed_features():
    """Hindsight enters features only where reviewed: the spine's end date and the prior rates
    of earlier sessions. A feature computed from the current bill's label fails here."""
    found = label_differences(label_uses(_walks()[2]), allowed_label_uses())
    assert not found, "\n".join(found)


def test_reviewed_list_has_no_current_state_field():
    """The list itself: no status flag, chapter id, current title or summary, and the
    Bills.csv last-action fields only through the provisional-events model (D-36)."""
    reviewed = allowed_sources()
    bad = [p for p in reviewed if p[1].lower() in forbidden_names()]
    assert not bad, bad
    last_action = {p: r for p, r in reviewed.items() if p[1].lower().startswith("last_")}
    assert last_action, "the live provisional path should read the last-action fields"
    wrong = {p: r for p, r in last_action.items() if r != {LAST_ACTION_READER}}
    assert not wrong, wrong


def test_every_feature_column_is_traced():
    """Each of the table's columns resolves to at least one raw column, so a lineage failure
    cannot hide a feature by returning nothing."""
    empty = [column for column, found in _walks()[0].items() if not found]
    assert not empty, empty


def test_unresolved_leaves_hold_no_column():
    """A leaf sqlglot cannot tie to a table may only be a constant or a row count; one that
    names a column would be a branch the walk silently drops."""
    unresolved = _walks()[1]
    assert not unresolved, "\n".join(unresolved)


def test_an_unplaceable_column_is_reported_not_dropped():
    """The leaf check can fail: in a copy of dim_bill, the LegiScan branch reads a column its
    table does not have, so lineage cannot place it."""
    models, schema = _inputs()
    original = "CAST(NULL AS DATE)                                         AS introduction_date,"
    assert models["dim_bill"].count(original) == 1, "dim_bill changed: update this test"
    broken = dict(models)
    broken["dim_bill"] = models["dim_bill"].replace(original, "passed AS introduction_date,")
    unresolved: list[str] = []
    walk(broken, schema, table="dim_bill", unresolved=unresolved)
    assert any(u.startswith("dim_bill.introduction_date: passed") for u in unresolved), unresolved


def test_a_status_flag_routed_through_an_alias_is_caught():
    """The raw check can fail: in a copy of dim_bill's compiled SQL, the Bills.csv `Passed`
    flag takes the name introduction_date, which feeds days_since_introduction."""
    models, schema = _inputs()
    original = "        introduction_date,\n        CASE WHEN regexp_matches(trim(patron_id)"
    assert models["dim_bill"].count(original) == 1, "dim_bill changed: update this test"
    leaky = dict(models)
    leaky["dim_bill"] = models["dim_bill"].replace(
        original,
        "        passed AS introduction_date,\n        CASE WHEN regexp_matches(trim(patron_id)",
    )
    raw = walk(leaky, schema)
    found = differences(merge(raw), allowed_sources(), raw)
    leak = [f for f in found if f.startswith("new raw column bronze.bills.passed")]
    assert leak and "days_since_introduction" in leak[0], found


def test_a_feature_computed_from_its_own_label_is_caught():
    """The label check can fail where the raw check cannot: floor_vote_count rewritten as the
    canary days-until-resolution, from the current bill's own label. Every raw column behind
    it is already allowed, so only the label walk sees it."""
    models, schema = _inputs()
    original = (
        "    CAST(coalesce(j.n_floor_cum, 0) AS INTEGER)                                "
        "AS floor_vote_count\nFROM joined AS j\n"
    )
    assert models[FEATURE_TABLE].count(original) == 1, "feat_bill_day changed: update this test"
    leaky = dict(models)
    leaky[FEATURE_TABLE] = models[FEATURE_TABLE].replace(
        original,
        "    CAST(canary.resolution_date - j.snapshot_date AS INTEGER) AS floor_vote_count\n"
        "FROM joined AS j\n"
        "LEFT JOIN label_bill_outcome AS canary ON canary.bill_key = j.bill_key\n",
    )
    found = label_differences(
        label_uses(walk(leaky, schema, stop_at=LABEL_MODELS)), allowed_label_uses()
    )
    assert any(
        f.startswith("new label use label_bill_outcome.resolution_date read by feat_bill_day")
        and "floor_vote_count" in f
        for f in found
    ), found
