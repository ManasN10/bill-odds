"""Score every in-scope bill of the live session with a published model.

    uv run python -m model.score_live --model baseline2 --dry-run

For each in-scope bill of the live session (config/splits.yaml `live_session`):
- **open bills** get p_law = the model's probability as of the warehouse's last day of data,
  plus a trajectory: the same model applied to each of the bill's forecast rows (the spine);
- **resolved bills** (enacted, failed, incorporated, continued) get no probability: the site
  shows their outcome instead.

**Training/serving parity (invariant 1).** The live stage is computed by the same rule as the
`current_stage` feature: the highest milestone M1-M3 among the bill's events dated on or before
the as-of day. `tests/test_baselines.py` checks the two agree on historical rows.

Output: `data/_local/scores/<model>.json` (one row per bill). Only `--dry-run` exists until
Phase 5, when CI writes the real snapshots (invariant 5: local runs never touch the audit log).
"""

from __future__ import annotations

import argparse
import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

import duckdb
import yaml

from ingest.build_warehouse import DB_PATH
from model.baselines import BASELINE2_CSV, load_rates

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCAL_SCORES = REPO_ROOT / "data" / "_local" / "scores"
SPLITS_YAML = REPO_ROOT / "config" / "splits.yaml"
MODELS = {"baseline2": "baseline2-v0"}  # model name -> published model_version

log = logging.getLogger("model.score_live")


@dataclass
class BillScore:
    bill_key: str
    bill_number: str
    status: str  # open | enacted | failed | incorporated | continued
    current_stage: int
    is_short_session: bool
    p_law: float | None  # None for resolved bills
    trajectory: list[tuple[str, float]] = field(default_factory=list)  # (ISO date, p)


class NoRateError(ValueError):
    """An open bill sits in a (session length, stage) cell the model has no rate for."""


def rate_for(rates: dict[tuple[bool, int], float], is_short: bool, stage: int, bill: str) -> float:
    """Baseline 2's rate for one bill, or an error that names the bill.

    The rates cover stages 0-3. An open bill at stage 4 (a chapter, yet not resolved) means the
    outcome label and the event log disagree, which a person must look at (invariant 9). A bare
    KeyError would stop the run without saying which bill or why.
    """
    try:
        return rates[(bool(is_short), int(stage))]
    except KeyError:
        raise NoRateError(
            f"{bill}: no Baseline 2 rate for stage {stage} "
            f"(is_short_session={bool(is_short)}); rates cover stages 0-3, so an open bill here "
            "means its outcome label and its events disagree"
        ) from None


def live_session_code(splits_path: Path = SPLITS_YAML) -> str:
    """The live regular session, e.g. 2027 -> '20271'."""
    return f"{int(yaml.safe_load(splits_path.read_text())['live_session'])}1"


def stage_as_of(con: duckdb.DuckDBPyConnection, session_code: str, as_of: date) -> dict[str, int]:
    """current_stage per bill on `as_of`: the highest milestone among events dated <= as_of.

    The same rule as feat_bill_day's current_stage (its [3] and [4] CTEs).
    """
    rows = con.execute(
        """
        SELECT bill_key,
               coalesce(max(CASE milestone WHEN 'M1' THEN 1 WHEN 'M2' THEN 2 WHEN 'M3' THEN 3
                                           WHEN 'M4' THEN 4 END), 0)
        FROM fact_bill_event
        WHERE session_code = ? AND event_date <= ?
        GROUP BY bill_key
        """,
        [session_code, as_of],
    ).fetchall()
    return {k: int(s) for k, s in rows}


def score_session(
    con: duckdb.DuckDBPyConnection, session_code: str, rates: dict[tuple[bool, int], float]
) -> tuple[date, list[BillScore]]:
    """Baseline 2 for every in-scope bill of the session, as of its last day of data."""
    as_of, short = con.execute(
        """SELECT data_through_date, scheduled_length_days < 60
           FROM dim_session WHERE session_code = ?""",
        [session_code],
    ).fetchone()
    stages = stage_as_of(con, session_code, as_of)
    bills = con.execute(
        """
        SELECT b.bill_key, b.bill_number, o.terminal_class
        FROM dim_bill AS b JOIN label_bill_outcome AS o USING (bill_key)
        WHERE b.session_code = ? AND b.is_in_scope
        ORDER BY b.bill_number
        """,
        [session_code],
    ).fetchall()
    # The trajectory: the model on each of the bill's forecast rows (end-of-day features).
    history: dict[str, list[tuple[str, float]]] = {}
    for key, d, stage, is_short in con.execute(
        """SELECT bill_key, snapshot_date, current_stage, is_short_session FROM feat_bill_day
           WHERE session_code = ? AND snapshot_date <= ? ORDER BY bill_key, snapshot_date""",
        [session_code, as_of],
    ).fetchall():
        history.setdefault(key, []).append((d.isoformat(), rate_for(rates, is_short, stage, key)))

    scores = []
    for key, number, terminal in bills:
        stage = stages.get(key, 0)
        is_open = terminal == "open"
        p = rate_for(rates, short, stage, number) if is_open else None
        trajectory = history.get(key, [])
        if is_open and (not trajectory or trajectory[-1][0] != as_of.isoformat()):
            trajectory = [*trajectory, (as_of.isoformat(), p)]
        scores.append(BillScore(key, number, terminal, stage, bool(short), p, trajectory))
    return as_of, scores


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", choices=sorted(MODELS), default="baseline2")
    parser.add_argument(
        "--dry-run", action="store_true", help="write to data/_local/ only (until Phase 5)"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not args.dry_run:
        parser.error("only --dry-run exists until Phase 5: CI alone writes snapshots")
    rates = load_rates(BASELINE2_CSV)
    session_code = live_session_code()
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        as_of, scores = score_session(con, session_code, rates)
    out = LOCAL_SCORES / f"{args.model}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"model": args.model, "model_version": MODELS[args.model],
               "session_code": session_code, "as_of": as_of.isoformat(),
               "scores": [asdict(s) for s in scores]}  # fmt: skip
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n")
    tmp.replace(out)
    n_open = sum(s.status == "open" for s in scores)
    log.info("event=scored model=%s session_code=%s as_of=%s bills=%d open=%d path=%s",
             args.model, session_code, as_of, len(scores), n_open, out)  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
