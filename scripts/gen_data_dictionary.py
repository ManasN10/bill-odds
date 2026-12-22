"""Generate docs/DATA_DICTIONARY.md from the contracts and descriptions.yaml (Phase 1, D-34.8).

    uv run python scripts/gen_data_dictionary.py           # write docs/DATA_DICTIONARY.md
    uv run python scripts/gen_data_dictionary.py --check   # exit 1 if the committed file is stale

Three inputs, one output:
* the frozen contracts in `ingest/contracts/` say what is mechanical: which bronze columns each
  table has, their types, which may be blank, the primary key, row bounds, the eras and sessions;
* `ingest/contracts/descriptions.yaml`, written by hand, says what it all means;
* `model/feature_registry.yaml` lists the model's inputs: active features (columns of
  feat_bill_day) and derived features (computed in Python from active ones).

The script fails if a bronze column has no description, or a description names a column that
does not exist, so the dictionary cannot silently drift from the data. The output has no
timestamps and a fixed order, so regenerating it is idempotent and `--check` can compare bytes.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import yaml  # noqa: E402

from ingest.settings import CONTRACTS_DIR  # noqa: E402
from ingest.sources import (  # noqa: E402
    BLOB_FILES,
    BLOB_URL,
    LEGACY_FILES,
    LEGACY_URL,
    LEGISCAN_API,
    LEGISCAN_PEOPLE_ONLY_ROLES,
    LEGISCAN_SESSIONS,
    LIS_SESSIONS,
    LIVE_VERSIONED_FILES,
    Era,
)
from ingest.to_parquet import LEGISCAN_TABLES, PROVENANCE  # noqa: E402
from ingest.validate import (  # noqa: E402
    Contract,
    JsonField,
    load_contract,
    load_legiscan_contract,
)

OUT = REPO / "docs" / "DATA_DICTIONARY.md"
REGISTRY = REPO / "model" / "feature_registry.yaml"
DESCRIPTIONS = CONTRACTS_DIR / "descriptions.yaml"


@dataclass
class Col:
    name: str
    type: str
    nullable: bool | None  # None: not stated by the contract
    eras: set[str] = field(default_factory=set)
    note: str = ""  # e.g. "optional field" or "original text of …"


# --- LIS ----------------------------------------------------------------------------------------

_LIS_TYPES = {"date": "date", "datetime": "timestamp", "flag": "string", "int": "string"}


def lis_contracts() -> dict[str, list[Contract]]:
    """LIS contracts grouped by bronze table."""
    out: dict[str, list[Contract]] = {}
    for era, files in ((Era.LIS_LEGACY, LEGACY_FILES), (Era.LIS_BLOB, BLOB_FILES)):
        for file in files:
            c = load_contract(era, file)
            out.setdefault(c.table, []).append(c)
    return out


def lis_columns(contracts: list[Contract]) -> list[Col]:
    """Bronze columns of one LIS table, merged across eras, in bronze order."""
    cols: dict[str, Col] = {}
    for c in contracts:
        for col in c.columns:
            bronze_type = _LIS_TYPES.get(col.type, "string")
            entry = cols.setdefault(col.rename, Col(col.rename, bronze_type, col.nullable))
            entry.eras.add(c.era.value)
            entry.nullable = bool(entry.nullable) or col.nullable
            if col.type in ("date", "datetime"):
                raw = cols.setdefault(f"{col.rename}_raw", Col(f"{col.rename}_raw", "string", None))
                raw.eras.add(c.era.value)
                raw.note = f"original text of `{col.rename}`"
        row = cols.setdefault("file_row_number", Col("file_row_number", "int64", False))
        row.eras.add(c.era.value)
    return list(cols.values())


# --- LegiScan -----------------------------------------------------------------------------------


def _json_type(f: JsonField) -> str:
    kinds = set(f.types) - {"null"}
    if kinds == {"int"}:
        return "int64"
    return "string"


def _legiscan_cols(fields: dict[str, JsonField], date_fields: set[str]) -> list[Col]:
    """Bronze columns for a flat object, following to_parquet's rules: dates gain `_raw`, and a
    list or object value is stored as JSON text."""
    out: list[Col] = []
    for name, f in fields.items():
        if name in date_fields:
            out.append(Col(name, "date", None, {"legiscan"}))
            out.append(
                Col(f"{name}_raw", "string", None, {"legiscan"}, f"original text of `{name}`")
            )
            continue
        out.append(
            Col(
                name,
                _json_type(f),
                None,
                {"legiscan"},
                "" if f.required else "optional: absent in some sessions",
            )
        )
    return out


def _parent(*names_types: tuple[str, str]) -> list[Col]:
    return [Col(n, t, False, {"legiscan"}) for n, t in names_types]


def legiscan_columns() -> dict[str, list[Col]]:
    """Bronze columns of each LegiScan table, derived from the bill, people and vote contracts."""
    bill = load_legiscan_contract("bill")
    people = load_legiscan_contract("people")
    vote = load_legiscan_contract("vote")
    nested_dates = {d.split(".", 1)[0] for d in bill.date_fields if "." in d}
    top_dates = {d for d in bill.date_fields if "." not in d}

    bill_cols = []
    for name, f in bill.fields.items():
        if name in ("history", "sponsors", "texts"):
            continue  # own tables
        if set(f.types) & {"list", "dict"}:
            bill_cols.append(Col(f"{name}_json", "string", None, {"legiscan"}))
        elif name in top_dates:
            bill_cols += _legiscan_cols({name: f}, {name})
        else:
            bill_cols += _legiscan_cols({name: f}, set())

    def child(list_name: str, pos: str) -> list[Col]:
        dates = {"date"} if list_name in nested_dates else set()
        parent = _parent(("bill_id", "int64"), ("bill_number", "string"), (pos, "int64"))
        return parent + _legiscan_cols(bill.nested[list_name], dates)

    rolls = {k: v for k, v in vote.fields.items() if k != "votes"}
    return {
        "legiscan_bills": bill_cols,
        "legiscan_history": child("history", "history_position"),
        "legiscan_sponsors": child("sponsors", "list_position"),
        "legiscan_texts": child("texts", "list_position"),
        "legiscan_roll_calls": _legiscan_cols(rolls, set(vote.date_fields)),
        "legiscan_votes": _parent(("roll_call_id", "int64"), ("vote_position", "int64"))
        + _legiscan_cols(vote.nested["votes"], set()),
        "legiscan_people": _legiscan_cols(people.fields, set()),
    }


# --- Rendering ----------------------------------------------------------------------------------


def _md(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def _feature_rows() -> list[str]:
    """The model features section: every active and derived feature of the registry, in its
    order. Excluded candidates are only counted; their reasons stay in the registry."""
    registry = yaml.safe_load(REGISTRY.read_text(encoding="utf-8"))
    used = [f for f in registry["features"] if f["status"] in ("active", "derived")]
    n_excluded = sum(f["status"] == "excluded" for f in registry["features"])
    out = [
        "## Model features",
        "",
        "The stage models' inputs, from `model/feature_registry.yaml`. Each row of the feature "
        "table `feat_bill_day` is one bill on one day d, keyed by "
        + ", ".join(f"`{k}`" for k in registry["keys"])
        + ", and every value is as of the end of d (invariant 1). An **active** feature is a "
        "column of that table; a **derived** feature is computed in Python from active features "
        "of the same row, by the one function named, for history and live alike. "
        f"{n_excluded} candidate features are excluded; the registry gives each one's reason.",
        "",
        "| feature | status | type | meaning | as of d |",
        "|---|---|---|---|---|",
    ]
    for f in used:
        as_of = f["as_of_rule"]
        if f["status"] == "derived":
            inputs = ", ".join(f"`{x}`" for x in f["derived_from"])
            as_of = f"{as_of} Inputs: {inputs}; computed by `{f['computed_by']}`."
        out.append(
            f"| `{f['name']}` | {f['status']} | {f['type']} | {_md(f['definition'])} | "
            f"{_md(as_of)} |"
        )
    return out


class MissingDescription(ValueError):
    pass


def _describe(table: str, cols: list[Col], desc: dict, common: dict) -> list[str]:
    """Rows of the column table; fails on any column without a description and vice versa."""
    written = desc.get("columns") or {}
    known = {c.name for c in cols}
    missing = [c.name for c in cols if c.name not in written and not c.name.endswith("_raw")]
    if c_missing := [m for m in missing if m not in common]:
        raise MissingDescription(f"{table}: no description for {c_missing}")
    stale = sorted(set(written) - known)
    if stale:
        raise MissingDescription(f"{table}: descriptions.yaml names unknown columns {stale}")
    rows = []
    for c in cols:
        if c.name in written:
            meaning = written[c.name]
        elif c.name.endswith("_raw"):
            meaning = common["raw_suffix"]
        else:
            meaning = common[c.name]
        null = "" if c.nullable is None else ("yes" if c.nullable else "no")
        eras = ", ".join(sorted(c.eras))
        extra = f" *({c.note})*" if c.note else ""
        rows.append(f"| `{c.name}` | {c.type} | {null} | {eras} | {_md(meaning)}{extra} |")
    return rows


def _provenance_rows(common: dict) -> list[str]:
    types = {"fetched_at_utc": "timestamp (UTC)"}
    return [
        f"| `{p}` | {types.get(p, 'string')} | no | all | {_md(common[p])} |" for p in PROVENANCE
    ]


def _table_header() -> list[str]:
    return [
        "| Column | Type | Blank allowed | Eras | Meaning |",
        "|---|---|---|---|---|",
    ]


def _session_list(era: Era) -> str:
    return ", ".join(s for s, e in LIS_SESSIONS.items() if e is era)


def render() -> str:
    desc = yaml.safe_load(DESCRIPTIONS.read_text(encoding="utf-8"))
    common = desc["common_columns"]
    tables = desc["tables"]
    lis = lis_contracts()
    leg = legiscan_columns()
    unknown = sorted(set(tables) - set(lis) - set(leg))
    if unknown:
        raise MissingDescription(f"descriptions.yaml describes unknown tables {unknown}")
    undescribed = sorted((set(lis) | set(leg)) - set(tables))
    if undescribed:
        raise MissingDescription(f"no description for tables {undescribed}")

    out = [
        "# Data dictionary",
        "",
        "<!-- Generated by scripts/gen_data_dictionary.py from ingest/contracts/. Do not edit by "
        "hand: edit ingest/contracts/descriptions.yaml and regenerate. -->",
        "",
        "Every table in the **bronze** layer, the first layer of the warehouse: one table per "
        "source file (LIS) or per object type (LegiScan), every original value kept, plus "
        "provenance columns that name the exact download each row came from. Phase 2 builds "
        "everything else from these tables. How the files are fetched, checked and loaded is in "
        "`ingest/README.md`; the decisions behind them are in `docs/DECISIONS.md`.",
        "",
        "**Layout.** `data/warehouse/bronze/<table>/session_code=<code>/part-<stamp>__<sha12>"
        ".parquet`, one part per source version. Closed sessions keep one part. In the live "
        f"session, {', '.join(sorted(LIVE_VERSIONED_FILES))} keep every hourly version, stacked. "
        "For the newest version, keep the rows whose `fetched_at_utc` equals the partition's "
        "maximum; for the version known at time *t*, use the largest `fetched_at_utc` at or "
        "before *t*. A query that skips this filter counts every version. Read with DuckDB as "
        "`read_parquet('…/*/*.parquet', hive_partitioning=true, hive_types_autocast=false)` so "
        "`session_code` stays text.",
        "",
        "**Attribution.** LIS data: Virginia Division of Legislative Automated Systems, "
        "https://lis.virginia.gov/data-files. Only derived data is published; the original CSV "
        "files are never redistributed. LegiScan data: LegiScan, licensed CC BY 4.0.",
        "",
        '**Blank allowed** comes from the contract: "no" means the column was never blank in any '
        "in-scope session, and a blank now fails validation. LegiScan contracts check presence "
        "and JSON type instead of blanks.",
        "",
        "## Sources",
        "",
        "| Era | Source | Sessions | Update cadence | Terms |",
        "|---|---|---|---|---|",
    ]
    for era in ("lis_blob", "lis_legacy", "legiscan"):
        e = desc["eras"][era]
        out.append(
            f"| `{era}` | {_md(e['name'])} | {_md(e['sessions_note'])} | {_md(e['cadence'])} "
            f"| {_md(e['terms'])} |"
        )
    out += [
        "",
        "## Provenance columns (every table)",
        "",
        *_table_header(),
        *_provenance_rows(common),
        "",
        "## Contents",
        "",
    ]
    order = sorted(lis) + list(LEGISCAN_TABLES)
    out += [f"- [`{t}`](#{t})" for t in order]  # GitHub keeps underscores in anchors
    out.append("- [Model features](#model-features)")
    out.append("")

    out.append("## LIS tables")
    out.append("")
    for t in sorted(lis):
        d = tables[t]
        contracts = lis[t]
        out += [f"### {t}", "", _md(d["meaning"]), ""]
        out.append(f"- **Grain:** {_md(d['grain'])}")
        out.append(f"- **As of:** {_md(d['as_of'])}")
        for c in contracts:
            if c.era is Era.LIS_BLOB:
                url = BLOB_URL.format(session_code="{session_code}", served_name=BLOB_FILES[c.file])
            else:
                url = LEGACY_URL.format(legacy_code="{yy}{type}", served_name=LEGACY_FILES[c.file])
            key = ", ".join(f"`{k}`" for k in c.primary_key) or "none (see quirks)"
            bounds = "; ".join(f"type {k}: at least {v}" for k, v in c.row_count.min_rows.items())
            live = ""
            if c.era is Era.LIS_BLOB and c.row_count.max_shrink_fraction is not None:
                live = (
                    f"; live session may not shrink more than {c.row_count.max_shrink_fraction:.0%}"
                )
            out.append(
                f"- **`{c.era.value}`** ({_session_list(c.era)}): `{url}`. Key: {key}. "
                f"Closed-session rows: {bounds or 'no bound'}{live}."
                + (f" Repairs: {', '.join(c.repairs)}." if c.repairs else "")
            )
        if d.get("quirks"):
            out.append("- **Quirks:**")
            out += [f"  - {_md(q)}" for q in d["quirks"]]
        out += ["", *_table_header(), *_describe(t, lis_columns(contracts), d, common), ""]

    out.append("## LegiScan tables")
    out.append("")
    leg_sessions = ", ".join(s.session_code for s in LEGISCAN_SESSIONS)
    people_only = ", ".join(
        s.session_code for s in LEGISCAN_SESSIONS if s.role in LEGISCAN_PEOPLE_ONLY_ROLES
    )
    out += [
        f"All seven come from one dataset ZIP per session ({leg_sessions}), fetched through "
        f"`{LEGISCAN_API}` (`getDatasetList`, then `getDataset`). Sessions {people_only} load "
        "`legiscan_people` only (member party, D-25). Child tables keep the id of the bill or "
        "roll call they hang from.",
        "",
    ]
    for t in LEGISCAN_TABLES:
        d = tables[t]
        out += [f"### {t}", "", _md(d["meaning"]), ""]
        out.append(f"- **Grain:** {_md(d['grain'])}")
        out.append(f"- **As of:** {_md(d['as_of'])}")
        if d.get("quirks"):
            out.append("- **Quirks:**")
            out += [f"  - {_md(q)}" for q in d["quirks"]]
        out += ["", *_table_header(), *_describe(t, leg[t], d, common), ""]
    out += [*_feature_rows(), ""]
    return "\n".join(out).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="fail if the committed file is stale")
    args = ap.parse_args(argv)
    text = render()
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print(
                f"{OUT.relative_to(REPO)} is stale: run "
                "`uv run python scripts/gen_data_dictionary.py` and commit the result",
                file=sys.stderr,
            )
            return 1
        print(f"{OUT.relative_to(REPO)} is up to date")
        return 0
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(REPO)} ({len(text.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
