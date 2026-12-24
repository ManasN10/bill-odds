"""Build the DuckDB warehouse from bronze Parquet with dbt (D-11).

    uv run python -m ingest.build_warehouse                # dbt build: seeds, models, tests
    uv run python -m ingest.build_warehouse --tests-only   # dbt test against the last build
    uv run python -m ingest.build_warehouse --select label_bill_outcome+

What this wrapper adds on top of `dbt build`:

1. **Config as data.** dbt cannot read YAML, and SQL must never hardcode a date. So the runner
   first flattens `config/session_calendar.yaml`, `config/political_context.yaml` and
   `config/excluded_bills.yaml` into small Parquet files under `data/warehouse/config/`, which
   the dbt project declares as sources. Changing a date in the YAML changes the warehouse on the
   next build, and nowhere else.
2. **One working directory.** dbt runs from the repo root, so the relative paths in
   `sql/profiles.yml` and `sql/models/sources.yml` always resolve the same way.
3. **Evidence.** After a build it logs the row count of every model, so a run's log shows what
   was built, not just that something was.
4. **Fail loud (invariant 9).** Any failing model or test exits non-zero.

Exit codes: 0 success; 1 a model or test failed; 2 bad configuration.
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import duckdb
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
PROJECT_DIR = REPO_ROOT / "sql"
WAREHOUSE_DIR = REPO_ROOT / "data" / "warehouse"
CONFIG_OUT = WAREHOUSE_DIR / "config"
DB_PATH = WAREHOUSE_DIR / "bill_odds.duckdb"

log = logging.getLogger("build_warehouse")


class ConfigError(Exception):
    """A config file cannot be flattened (missing key, bad date)."""


# ---------------------------------------------------------------------------
# Config → Parquet. Pure functions return rows; one writer does the I/O.
# ---------------------------------------------------------------------------


def session_date_rows(calendar: dict) -> list[dict]:
    """One row per (session_code, date_name) from session_calendar.yaml.

    `prefiling_ends` is a datetime (10:00 a.m. ET on day 1); we keep its calendar date, because
    LIS action dates are dates too. The status column (official / estimated / verify) travels
    with the date so the SQL can refuse to treat an estimate as settled if it needs to.
    """
    rows = []
    for code, sess in calendar["sessions"].items():
        for name, spec in (sess.get("dates") or {}).items():
            raw = spec.get("date", spec.get("datetime"))
            if isinstance(raw, datetime):
                value = raw.date()
            elif isinstance(raw, date):
                value = raw
            elif isinstance(raw, str):
                value = datetime.fromisoformat(raw).date()
            else:
                raise ConfigError(f"{code}.{name}: no date")
            rows.append(
                {
                    "session_code": str(code),
                    "date_name": name,
                    "date_value": value,
                    "date_status": spec.get("status", ""),
                }
            )
    return sorted(rows, key=lambda r: (r["session_code"], r["date_name"]))


def session_rows(calendar: dict, context: dict) -> list[dict]:
    """One row per session: year, kind, length, and the political context of its year."""
    rows = []
    for code, sess in calendar["sessions"].items():
        year = int(sess["year"])
        ctx = context["sessions"].get(year, {})
        rows.append(
            {
                "session_code": str(code),
                "session_year": year,
                "session_kind": sess["kind"],
                "scheduled_length_days": int(sess["scheduled_length_days"]),
                "can_continue_bills": bool(sess["can_continue_bills"]),
                "house_majority": ctx.get("house_majority"),
                "senate_majority": ctx.get("senate_majority"),
                "governor_party": ctx.get("governor_party"),
                "is_unified_government": ctx.get("unified_government"),
            }
        )
    return sorted(rows, key=lambda r: r["session_code"])


def excluded_bill_rows(excluded: dict) -> list[dict]:
    """Budget bills listed by number in excluded_bills.yaml (the belt-and-braces list)."""
    rows = []
    for code, bills in (excluded.get("budget_bills") or {}).items():
        for b in bills or []:
            rows.append({"session_code": str(code), "bill_number": b, "reason": "budget_bill"})
    for item in excluded.get("other") or []:
        rows.append(
            {
                "session_code": str(item["session_code"]),
                "bill_number": item["bill_number"],
                "reason": item.get("reason", "other"),
            }
        )
    return sorted(rows, key=lambda r: (r["session_code"], r["bill_number"]))


def write_config_parquet(out_dir: Path = CONFIG_OUT) -> dict[str, int]:
    """Flatten the three config files to Parquet; return row counts per file."""
    load = lambda name: yaml.safe_load((REPO_ROOT / "config" / name).read_text())  # noqa: E731
    calendar = load("session_calendar.yaml")
    context = load("political_context.yaml")
    excluded = load("excluded_bills.yaml")
    tables = {
        "session_dates": session_date_rows(calendar),
        "sessions": session_rows(calendar, context),
        "excluded_bills": excluded_bill_rows(excluded),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    counts = {}
    for name, rows in tables.items():
        if not rows:
            raise ConfigError(f"{name}: no rows")
        cols = list(rows[0])
        values, names = _values(rows, cols), ", ".join(cols)
        con.execute(f"CREATE OR REPLACE TABLE t AS SELECT * FROM (VALUES {values}) v({names})")
        tmp = out_dir / f".{name}.parquet.tmp"
        con.execute(f"COPY (SELECT * FROM t ORDER BY ALL) TO '{tmp}' (FORMAT parquet)")
        os.replace(tmp, out_dir / f"{name}.parquet")  # atomic: readers never see half a file
        counts[name] = len(rows)
    return counts


def _values(rows: list[dict], cols: list[str]) -> str:
    """Render rows as a SQL VALUES list with explicit literals (config is small and trusted)."""

    def lit(v: object) -> str:
        if v is None:
            return "NULL"
        if isinstance(v, bool):
            return "TRUE" if v else "FALSE"
        if isinstance(v, int):
            return str(v)
        if isinstance(v, date):
            return f"DATE '{v.isoformat()}'"
        return "'" + str(v).replace("'", "''") + "'"

    return ", ".join("(" + ", ".join(lit(r[c]) for c in cols) + ")" for r in rows)


# ---------------------------------------------------------------------------
# dbt
# ---------------------------------------------------------------------------


# The dbt vars that make a variant build (sql/dbt_project.yml) and their training values. A build
# of the training warehouse must leave them at these values, so an overlap, replay or canary
# build can never be mistaken for it.
VARIANT_DEFAULTS = {"overlap_source": "lis", "asof_date": None, "history_cover_date": None,
                    "inject_canary": False}  # fmt: skip


def run_dbt(
    command: str,
    select: str | None,
    *,
    db_path: Path = DB_PATH,
    dbt_vars: dict | None = None,
    work_dir: Path = WAREHOUSE_DIR,
    with_tests: bool = True,
    log_file: Path | None = None,
    exclude: str | None = None,
) -> bool:
    """Run one dbt command from the repo root; True if every node succeeded.

    dbt runs in a child process, not in-process: dbt-duckdb keeps its database connection open
    for the life of the process, which would lock us out of the row-count step afterwards.

    `db_path`, `dbt_vars` and `work_dir` exist for variant builds (see `build_variant`): the
    DuckDB file comes from the BILL_ODDS_DB_PATH variable that sql/profiles.yml reads, and a
    variant keeps its compiled SQL and logs in its own folder, so it never touches the training
    warehouse or its build artefacts.
    """
    if db_path.resolve() == DB_PATH.resolve():
        variant = {k: v for k, v in (dbt_vars or {}).items() if VARIANT_DEFAULTS.get(k, v) != v}
        if variant:
            raise ValueError(f"variant vars {variant} must not build the training warehouse")
    dbt = Path(sys.executable).with_name("dbt")
    args = [
        str(dbt),
        command,
        "--project-dir",
        str(PROJECT_DIR),
        "--profiles-dir",
        str(PROJECT_DIR),
        "--target-path",
        str(work_dir / "dbt_target"),
        "--log-path",
        str(work_dir / "dbt_logs"),
    ]
    if command == "build":
        # Seeds are reloaded from scratch: without this, dbt keeps an existing seed table's
        # columns, so a seed whose columns changed fails to load (or loads into stale columns).
        # Every model is a full table already, so a full refresh changes nothing else.
        args.append("--full-refresh")
        if not with_tests:
            args += ["--exclude-resource-type", "test"]
    if exclude:
        args += ["--exclude", exclude]
    if select:
        args += ["--select", select]
    if dbt_vars:
        args += ["--vars", yaml.safe_dump(dbt_vars, default_flow_style=True).strip()]
    env = {
        **os.environ,
        "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
        "DBT_USE_COLORS": "false",
        "BILL_ODDS_DB_PATH": str(db_path),
    }
    if log_file is None:
        return subprocess.run(args, cwd=REPO_ROOT, env=env, check=False).returncode == 0
    with open(log_file, "w") as fh:
        result = subprocess.run(
            args, cwd=REPO_ROOT, env=env, check=False, stdout=fh, stderr=subprocess.STDOUT
        )
    return result.returncode == 0


def build_variant(
    db_path: Path,
    dbt_vars: dict,
    *,
    select: str | None = None,
    with_tests: bool = False,
    quiet: bool = True,
    exclude: str | None = None,
) -> bool:
    """Build a variant warehouse into its own DuckDB file (never the training warehouse).

    Variants are the overlap build (`overlap_source: legiscan`, D-28) and as-of replays
    (`asof_date`, the truncation tests). They read the same bronze archive and config as the
    training build and differ only in the dbt vars. Assertions are skipped by default: several
    of them pin facts about the full data (golden outcomes, base rates) that a variant is
    expected to change. `select` limits the build (e.g. "+feat_bill_day", the features and
    everything they read); `exclude` drops nodes (the live build passes "tag:full_history", the
    assertions that hold only for the full data, D-50). Returns True if every model built.
    """
    # Absolute paths: dbt resolves a relative --target-path against sql/, not the repo root.
    db_path = db_path.resolve()
    if db_path == DB_PATH.resolve():
        raise ValueError("a variant build must not write into the training warehouse")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.unlink(missing_ok=True)
    write_config_parquet()
    work_dir = db_path.parent / (db_path.stem + "_dbt")
    work_dir.mkdir(parents=True, exist_ok=True)
    # dbt prints one line per model; a test suite running several replays only needs the
    # result, so a quiet build logs to a file in the variant's work folder.
    return run_dbt(
        "build",
        select,
        db_path=db_path,
        dbt_vars=dbt_vars,
        work_dir=work_dir,
        with_tests=with_tests,
        log_file=work_dir / "build.log" if quiet else None,
        exclude=exclude,
    )


def model_row_counts(db_path: Path = DB_PATH) -> list[tuple[str, int]]:
    """Row count of every table and view the build left in the main schema."""
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        names = [
            r[0]
            for r in con.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'main' ORDER BY table_name"
            ).fetchall()
        ]
        return [(n, con.execute(f'SELECT count(*) FROM "{n}"').fetchone()[0]) for n in names]
    finally:
        con.close()


def roll_call_join_rates(db_path: Path = DB_PATH) -> list[tuple[str, int, float]]:
    """Share of recorded votes in each session that matched a member-level roll call.

    D-32 asks for this at every build: a vote with no roll call still has its counts (from the
    action text), but no party breakdown, so a falling join rate means party-line features are
    computed on fewer votes. Returns (session_code, n_votes, join_rate); empty if fact_vote has
    not been built.
    """
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        exists = con.execute(
            "SELECT count(*) FROM information_schema.tables WHERE table_name = 'fact_vote'"
        ).fetchall()[0][0]
        if not exists:
            return []
        return [
            (r[0], int(r[1]), float(r[2]))
            for r in con.execute(
                "SELECT session_code, count(*), avg(has_roll_call::INT) "
                "FROM fact_vote GROUP BY session_code ORDER BY session_code"
            ).fetchall()
        ]
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--tests-only", action="store_true", help="run dbt test only")
    parser.add_argument("--select", help="dbt node selection, e.g. label_bill_outcome+")
    parser.add_argument(
        "--exclude", help="dbt nodes to skip; CI's empty build passes tag:needs_data"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    try:
        counts = write_config_parquet()
    except (ConfigError, KeyError, ValueError) as exc:
        log.error("event=config_error error=%s", exc)
        return 2
    log.info("event=config_written %s", " ".join(f"{k}={v}" for k, v in counts.items()))

    ok = run_dbt("test" if args.tests_only else "build", args.select, exclude=args.exclude)
    if DB_PATH.exists():
        for name, n in model_row_counts():
            log.info("event=row_count model=%s rows=%d", name, n)
        for session_code, n_votes, rate in roll_call_join_rates():
            log.info(
                "event=roll_call_join_rate session_code=%s votes=%d rate=%.4f",
                session_code,
                n_votes,
                rate,
            )
    if not ok:
        log.error("event=build_failed")
        return 1
    log.info("event=build_ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
