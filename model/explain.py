"""Explanations (D-55): which factors move a bill's forecast, in plain English.

    python -m model.explain --review 20        # 20 random 2025 backtest bills, for review
    python -m model.explain --importance       # global importance per stage

**Contributions per stage model** (`FittedStage.logit_contributions`), in log-odds:
- logistic regression: coefficient × (x - training mean), exact (the features are
  standardized, so the training mean is 0);
- LightGBM: TreeSHAP values (`pred_contrib`), the exact Shapley values of the trees: each
  feature's average marginal effect over every order in which features could be added;
- a blended stage averages the two, as the blend averages their log-odds.

**Effect on the headline, leave one group out.** For a bill at stage k with stage forecasts
p_j (j > k) and group contributions φ_gj,

    P    = cal_h( Π_j cal_j( p_j ) )
    P_-g = cal_h( Π_j cal_j( σ(logit p_j - φ_gj) ) )
    Δ_g  = P - P_-g   (percentage points)

that is, the forecast as it is minus the forecast with that group's push removed. Groups
(model/explanations.yaml) gather correlated features, so the top three are not near-duplicates.
The Δ's do not add up to P exactly, because the stages multiply and the calibrators bend; the
page says so.

**Global importance.** Mean |φ| per group and stage over the rows a stage model covers, for the
methodology page.

The review uses the 2025 backtest fold (stage models fitted on 2016-2024, calibrators on the
earlier folds' out-of-fold predictions), not the 2026 test session.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import polars as pl
import yaml

from ingest.build_warehouse import DB_PATH
from model import calibrate as cal
from model import matrix as mx
from model import train as tr
from model.splits import Fold, backtest_folds

REPO_ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = REPO_ROOT / "model" / "explanations.yaml"
IMPORTANCE_REPORT = REPO_ROOT / "reports" / "backtest" / "importance.md"
REVIEW_FILE = tr.WORK_DIR / "explanation_review.md"
STAGE_NAMES = {0: "not cleared committee", 1: "cleared its first committee",
               2: "passed its chamber of origin", 3: "passed both chambers"}  # fmt: skip
# Every sentence that states a fact about the bill on a given day names that day ("as of
# Dec 15"): a forecast is shown for days after the one its features describe (before day 1 a
# bill's latest weekly row can be six days old), and "yet" or "at the moment" would then read
# as true today. `{as_of}` is the row's snapshot_date, the day its features are true for.
SUBCOMMITTEE_TEXT = {
    "none": "As of {as_of}, no subcommittee had made a recommendation on it.",
    "report": "As of {as_of}, a subcommittee had recommended reporting it.",
    "table": "As of {as_of}, a subcommittee had recommended laying it on the table.",
    "pbi": "As of {as_of}, a subcommittee had recommended passing it by indefinitely.",
    "continue": "As of {as_of}, a subcommittee had recommended continuing it to the next session.",
    "other": "As of {as_of}, a subcommittee had acted on it in another way (for example "
    "striking it, incorporating it into another bill, or not recommending it).",
}
REVIEW_SEED = 7
MIN_EFFECT = 0.0005  # a factor moving the forecast by less than 0.05 points is not listed

log = logging.getLogger("model.explain")


def display_pct(p: float) -> str:
    """How a forecast is printed: whole percents, with the clipped ends shown as bounds."""
    if p < 0.01:
        return "under 1%"
    if p > 0.99:
        return "over 99%"
    return f"{100 * p:.0f}%"


def load_templates(path: Path = TEMPLATES) -> dict:
    return yaml.safe_load(path.read_text())


def group_of(column: str, groups: dict) -> str:
    """The group of a design column: 'committee_family=H:Rules' -> committee; an interaction
    'a*b' goes to the group of `a`; a missing indicator to its feature's group."""
    base = column.split("*")[0].split("=")[0].removesuffix("__missing")
    for name, g in groups.items():
        if base in g["features"]:
            return name
    raise KeyError(f"feature {base} has no explanation group")


@dataclass
class Chain:
    """The fitted stage models of one fold, with their calibrators."""

    fold: Fold
    stages: dict[int, dict]  # j -> {"choice", "models": {kind: FittedStage}, "cal": Calibrator}
    headline_cal: cal.Calibrator

    def stage_logits(self, rows: pl.DataFrame, groups: dict) -> dict[int, tuple]:
        """Per stage: raw log-odds and the group contributions (n_rows x n_groups)."""
        names = list(groups)
        out = {}
        for j, spec in self.stages.items():
            z_parts, phi_parts = [], []
            for model in spec["models"].values():
                p = model.predict(rows)
                z_parts.append(cal.logit(p))
                contrib, cols = model.logit_contributions(rows)
                phi = np.zeros((rows.height, len(names)))
                for c, col in enumerate(cols):
                    phi[:, names.index(group_of(col, groups))] += contrib[:, c]
                phi_parts.append(phi)
            out[j] = (np.mean(z_parts, axis=0), np.mean(phi_parts, axis=0))
        return out

    def forecast(
        self, rows: pl.DataFrame, logits: dict[int, np.ndarray], clipped: bool = True
    ) -> np.ndarray:
        stage = rows["current_stage"].to_numpy()
        prod = np.ones(rows.height)
        for j, z in logits.items():
            pj = self.stages[j]["cal"].apply(cal.sigmoid(z), clipped=clipped)
            prod *= np.where(stage < j, pj, 1.0)
        return self.headline_cal.apply(prod, clipped=clipped)


def fit_chain(frame: pl.DataFrame, fold: Fold, selected: dict) -> Chain:
    """Refit the chosen stage models for `fold` and fit each calibrator on the out-of-fold
    predictions of the folds before it (as the backtest does). A `none` calibrator fits
    nothing, so when every choice is `none` (D-55) the out-of-fold predictions are not read."""
    from model import evaluate as ev

    train = frame.filter(pl.col("session_year").is_in(fold.train_years))
    kinds = {*selected["calibration"]["stages"].values(), selected["calibration"]["headline"]}
    if kinds == {"none"}:
        stages = {}
        for j in mx.STAGE_MODELS:
            spec = selected["stages"][str(j)]
            names = ["linear", "tree"] if spec["choice"] == "blend" else [spec["choice"]]
            models = {kind: tr.fit_stage(train, j, cfg, fold.target_year, tr.features_for(cfg))
                      for kind in names for cfg in [tr.config_from_dict(spec[kind])]}  # fmt: skip
            stages[j] = {"choice": spec["choice"], "models": models, "cal": cal.Calibrator("none")}
        return Chain(fold, stages, cal.Calibrator("none"))
    stage = ev.stage_predictions(frame, selected)
    stages = {}
    for j in mx.STAGE_MODELS:
        spec = selected["stages"][str(j)]
        kinds = ["linear", "tree"] if spec["choice"] == "blend" else [spec["choice"]]
        models = {}
        for kind in kinds:
            cfg = tr.config_from_dict(spec[kind])
            models[kind] = tr.fit_stage(train, j, cfg, fold.target_year, tr.features_for(cfg))
        s = stage.filter((pl.col("stage") == j) & (pl.col("fold") < fold.target_year))
        s = s.filter(pl.col("final_stage") >= j - 1)
        y = (s["final_stage"] >= j).cast(pl.Int8).to_numpy()
        kind = selected["calibration"]["stages"][str(j)]
        stages[j] = {"choice": spec["choice"], "models": models,
                     "cal": cal.fit(kind, s["p"].to_numpy(), y)}  # fmt: skip
    # headline calibrator: refit on earlier folds' calibrated stage products
    stage_cal, _ = ev.calibrate_stages(stage, kinds=selected["calibration"]["stages"])
    rows = ev.headline(stage_cal, frame.filter(pl.col("session_year") < fold.target_year)
                       .filter(pl.col("session_year") >= ev.FIRST_FOLD), "p_cal")  # fmt: skip
    head_kind = selected["calibration"]["headline"]
    head = cal.fit(head_kind, rows["p_headline"].to_numpy(), rows["enacted"].to_numpy())
    return Chain(fold, stages, head)


def effects(chain: Chain, rows: pl.DataFrame, groups: dict) -> tuple[np.ndarray, np.ndarray]:
    """P per row and Δ_g (rows x groups): P minus the forecast with group g's push removed."""
    parts = chain.stage_logits(rows, groups)
    # Effects are measured before the published clip to [0.5%, 99.5%]; measured after it, a
    # bill at the bound would show no factors at all.
    raw = chain.forecast(rows, {j: z for j, (z, _) in parts.items()}, clipped=False)
    deltas = np.zeros((rows.height, len(groups)))
    for g in range(len(groups)):
        without = {j: z - phi[:, g] for j, (z, phi) in parts.items()}
        deltas[:, g] = raw - chain.forecast(rows, without, clipped=False)
    return cal.clip(raw), deltas


def as_of_text(row: dict) -> str:
    """The day a row's features are true for, as the sentences print it: "Dec 15". A row
    without its snapshot_date cannot be explained, so this fails rather than guess a day."""
    d = row["snapshot_date"]
    d = dt.date.fromisoformat(d) if isinstance(d, str) else d
    return f"{d:%b} {d.day}"


def _pct(v: float | None) -> str | None:
    return None if v is None else f"{100 * v:.0f}"


def _steps(n: int | None) -> str | None:
    if n is None:
        return None
    return "none" if n == 0 else f"{n} step" + ("" if n == 1 else "s")


def _money(row: dict) -> str | None:
    """The bill's money-committee state, from its values (never from the effect's sign)."""
    pending, rereferred = row.get("pending_in_money_committee"), row.get(
        "rereferred_to_money_committee")  # fmt: skip
    if pending is None and rereferred is None:
        return None
    as_of = as_of_text(row)
    if pending:
        return f"As of {as_of}, it is in a money committee, where many bills with a cost stop."
    if rereferred:
        return f"It was rereferred to a money committee and, as of {as_of}, is no longer there."
    return f"As of {as_of}, it is not in a money committee."


def _days(n: int | None) -> str | None:
    return None if n is None else f"{n} day" + ("" if n == 1 else "s")


def _workload(row: dict) -> str | None:
    """The committee's open bills and the days left before the deadline that applies to this
    bill, the two values behind `committee_congestion` (model/matrix.py). When the bill is not
    in a committee, `committee_backlog_as_of_d` is NULL (registry), and that absence is itself
    what the models see, so the sentence says so."""
    backlog = row.get("committee_backlog_as_of_d")
    as_of = as_of_text(row)
    if backlog is None:
        return f"As of {as_of}, it is not in a committee."
    bills = f"{backlog} bill" + ("" if backlog == 1 else "s")
    text = f"As of {as_of}, its committee has {bills} open, including this one"
    if row["current_stage"] < 2:
        days_left, deadline = row.get("days_to_crossover"), "crossover"
    else:
        days_left, deadline = row.get("days_to_committee_deadline"), "the committee deadline"
    if days_left is None or days_left <= 0:
        return text + "."
    return text + f", with {_days(days_left)} left before {deadline}."


def _fmt_values(row: dict) -> dict:
    """The bill's values as the templates print them; None where the value is missing."""
    crossover = row.get("days_to_crossover")
    if crossover is None:
        cross_text = "crossover date unknown"
    elif crossover > 0:
        cross_text = f"{_days(crossover)} before crossover"
    elif crossover == 0:
        cross_text = "crossover day"
    else:
        cross_text = f"{_days(-crossover)} after crossover"
    committee = row.get("committee_family")
    subcommittee = row.get("subcommittee_recommendation")
    as_of = as_of_text(row)
    if row.get("patron_is_majority"):
        majority = "belongs to the majority party in that chamber"
    else:
        majority = "does not belong to the majority party in that chamber"
    if row.get("patron_matches_governor_party"):
        governor = "shares the governor's party"
    else:
        governor = "does not share the governor's party"
    return {
        "stage_name": STAGE_NAMES.get(row["current_stage"], "its current stage"),
        "days_in_stage": _days(row.get("days_in_stage")),
        "committee": committee.split(":", 1)[-1] if committee else None,
        "kill_rate": _pct(row.get("committee_prior_kill_rate")),
        "subcommittee_text": SUBCOMMITTEE_TEXT[subcommittee or "none"].format(as_of=as_of)
        if (subcommittee or "none") in SUBCOMMITTEE_TEXT else None,
        "last_vote_pct": _pct(row.get("last_vote_margin")),
        "events_last_7d_text": _steps(row.get("events_last_7d")),
        "money_text": _money(row),
        "workload_text": _workload(row),
        "days_to_crossover_text": cross_text,
        "prefiled_text": "prefiled before the session" if row.get("is_prefiled")
        else "filed during the session",
        "days_since_introduction": _days(row.get("days_since_introduction")),
        "chamber": "Senate" if row.get("is_senate_bill") else "House of Delegates",
        "patron_rate": _pct(row.get("patron_prior_pass_rate")),
        "majority_text": majority,
        "governor_text": governor,
        "as_of": as_of,
    }  # fmt: skip


def sentence(group: str, direction: str, row: dict, templates: dict) -> str:
    """Fill the group's template with the bill's values; fall back when a value is missing.
    A dated group's fallback names the day too, so it is filled with `as_of` alone."""
    g = templates["groups"][group]
    values = _fmt_values(row)
    text = g[direction]
    fallback = g["fallback"].format(as_of=values["as_of"])
    try:
        filled = text.format(**values)
    except (KeyError, IndexError):
        return fallback
    needed = [k for k in values if "{" + k + "}" in text]
    if any(values[k] is None for k in needed):
        return fallback
    return filled


def explain_rows(chain: Chain, rows: pl.DataFrame, templates: dict, top: int = 3) -> list[dict]:
    """Per row: the forecast and the top `top` factors raising and lowering it."""
    groups = templates["groups"]
    names = list(groups)
    p, deltas = effects(chain, rows, groups)
    out = []
    for i, row in enumerate(rows.iter_rows(named=True)):
        order = np.argsort(-np.abs(deltas[i]), kind="stable")
        ups = [g for g in order if deltas[i, g] >= MIN_EFFECT][:top]
        downs = [g for g in order if deltas[i, g] <= -MIN_EFFECT][:top]
        out.append({
            "bill_key": row["bill_key"], "snapshot_date": str(row["snapshot_date"]),
            "current_stage": row["current_stage"], "p": float(p[i]),
            "up": [(names[g], float(deltas[i, g]), sentence(names[g], "up", row, templates))
                   for g in ups],
            "down": [(names[g], float(deltas[i, g]), sentence(names[g], "down", row, templates))
                     for g in downs],
        })  # fmt: skip
    return out


def importance(chain: Chain, frame: pl.DataFrame, groups: dict) -> pl.DataFrame:
    """Mean |φ| per group and stage over the rows each stage model covers in the fold's
    session."""
    target = frame.filter(pl.col("session_year") == chain.fold.target_year)
    names = list(groups)
    rows = []
    for j in mx.STAGE_MODELS:
        covered = mx.stage_rows(target, j)
        parts = chain.stage_logits(covered, groups)
        _, phi = parts[j]
        for g, name in enumerate(names):
            rows.append({"stage": f"P{j}", "group": name,
                         "mean_abs_logit": float(np.abs(phi[:, g]).mean())})  # fmt: skip
    return pl.DataFrame(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--review", type=int, default=0, help="explain N random 2025 bills")
    parser.add_argument("--importance", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    templates = load_templates()
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        frame = tr.load_frame(con)
    selected = json.loads(tr.SELECTED.read_text())
    if "calibration" not in selected:
        raise SystemExit(
            "no calibration choice in model/selected_config.json: run "
            "`python -m model.evaluate --backtest` after `model.train select`"
        )
    fold = backtest_folds()[-1]
    chain = fit_chain(frame, fold, selected)
    if args.importance:
        imp = importance(chain, frame, templates["groups"])
        wide = imp.pivot(on="stage", index="group", values="mean_abs_logit").sort("group")
        lines = ["# Global importance", "",
                 "Written by `python -m model.explain --importance`. Mean |contribution| in",
                 "log-odds per factor group and stage model, over the rows each stage model",
                 f"covers in the {fold.target_year} backtest session (models fitted on",
                 f"{fold.train_years[0]}-{fold.train_years[-1]}).", "",
                 "| group | " + " | ".join(c for c in wide.columns if c != "group") + " |",
                 "|---|" + "---:|" * (len(wide.columns) - 1)]  # fmt: skip
        for row in wide.iter_rows(named=True):
            lines.append(f"| {row['group']} | " + " | ".join(
                f"{row[c]:.3f}" for c in wide.columns if c != "group") + " |")  # fmt: skip
        IMPORTANCE_REPORT.write_text("\n".join(lines) + "\n")
    if args.review:
        target = frame.filter(pl.col("session_year") == fold.target_year)
        flags = ["is_launch", "is_crossover_eve", "is_adjournment_eve"]
        pool = target.filter(pl.any_horizontal(flags))
        # distinct bills, each at one of its checkpoint days
        bills = pool["bill_key"].unique().sort().sample(n=args.review, seed=REVIEW_SEED)
        sample = (
            pool.filter(pl.col("bill_key").is_in(bills.implode()))
            .sort("bill_key", "snapshot_date")
            .filter(pl.int_range(pl.len()).shuffle(seed=REVIEW_SEED).over("bill_key") == 0)
        )
        out = explain_rows(chain, sample, templates)
        lines = ["# Explanation review (2025 backtest bills)", ""]
        for e in out:
            lines += [f"## {e['bill_key']} on {e['snapshot_date']} (stage {e['current_stage']}): "
                      f"{display_pct(e['p'])}", ""]  # fmt: skip
            if not e["up"] and not e["down"]:
                lines.append("- No single factor moves this forecast by 0.05 points or more.")
            for name, d, text in e["up"]:
                lines.append(f"- up {100 * d:+.1f} pts ({name}): {text}")
            for name, d, text in e["down"]:
                lines.append(f"- down {100 * d:+.1f} pts ({name}): {text}")
            lines.append("")
        REVIEW_FILE.parent.mkdir(parents=True, exist_ok=True)
        REVIEW_FILE.write_text("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
