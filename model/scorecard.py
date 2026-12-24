"""The site's scorecard (Phase 4): accuracy numbers copied from the committed reports, never
recomputed.

Two sources, both written by `model.evaluate` and committed:
- `reports/test_2026/result.json`: the one-time 2026 test (D-06), per checkpoint, with paired
  bootstrap intervals, reliability bins with Wilson intervals, and calibration by patron party.
- `reports/backtest/summary.md`: the 2019-2025 rolling-origin backtest. Its means over folds
  and their bootstrap intervals exist only in this rendered report (the saved result it was
  rendered from stays in data/_local/), so its tables are parsed here. A table that is not
  where it should be, or a cell that does not parse, raises: a changed report never yields a
  silently wrong scorecard.

`model/reconcile.py` rebuilds this from the reports and compares it with the published file.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from model import web_contract as wc

REPO_ROOT = Path(__file__).resolve().parents[1]
TEST_RESULT = REPO_ROOT / "reports" / "test_2026" / "result.json"
BACKTEST_SUMMARY = REPO_ROOT / "reports" / "backtest" / "summary.md"
CHECKPOINTS = ["at_filing", "launch", "crossover_eve", "adjournment_eve"]
BACKTEST_MODELS = ["staged", "direct_lr", "B1", "B2", "B3"]

_NUM = r"-?\d+(?:\.\d+)?"
_CI = re.compile(rf"^({_NUM}) \[({_NUM}), ({_NUM})\]$")


class ReportFormatError(ValueError):
    """A report no longer has the shape this module reads."""


def _ci(cell: str) -> wc.Estimate:
    m = _CI.match(cell.strip())
    if not m:
        raise ReportFormatError(f"not 'value [lo, hi]': {cell!r}")
    return wc.Estimate(value=float(m[1]), lo=float(m[2]), hi=float(m[3]))


def _section(text: str, heading: str, level: int = 2) -> str:
    """The text under a markdown heading, up to the next heading of the same or higher level."""
    marks = "#" * level
    m = re.search(rf"^{marks} {re.escape(heading)}\s*$", text, flags=re.M)
    if not m:
        raise ReportFormatError(f"no section {marks} {heading}")
    rest = text[m.end() :]
    end = re.search(rf"^#{{1,{level}}} ", rest, flags=re.M)
    return rest[: end.start()] if end else rest


def _table(text: str) -> list[dict[str, str]]:
    """The first markdown table in `text`, as rows keyed by header."""
    lines = [ln for ln in text.splitlines() if ln.startswith("|")]
    if len(lines) < 3:
        raise ReportFormatError("no table")
    cells = lambda ln: [c.strip() for c in ln.strip().strip("|").split("|")]  # noqa: E731
    header = cells(lines[0])
    rows = []
    for ln in lines[2:]:
        row = cells(ln)
        if len(row) != len(header):
            raise ReportFormatError(f"row width {len(row)} != header {len(header)}: {ln}")
        rows.append(dict(zip(header, row, strict=True)))
    return rows


# ---------------------------------------------------------------- the 2026 test
def _bins(reliability: list[dict]) -> list[wc.ReliabilityBin]:
    return [
        wc.ReliabilityBin(
            lo=b["bin_lo"], hi=b["bin_hi"], n=b["n"], mean_p=b["mean_p"],
            observed=b["observed"], wilson_lo=b["wilson_lo"], wilson_hi=b["wilson_hi"],
        )
        for b in reliability
        if b["n"] > 0
    ]  # fmt: skip


def test_2026(path: Path = TEST_RESULT) -> wc.TestResult:
    r = json.loads(path.read_text())
    attempt = json.loads((path.parent / "attempt.json").read_text())["attempts"][-1]
    out = []
    for c in CHECKPOINTS:
        cp = r["metrics"]["checkpoints"][c]
        s, b3 = cp["models"]["staged"], cp["models"]["B3"]
        out.append(wc.TestCheckpoint(
            checkpoint=c, n_bills=cp["n_bills"], n_clusters=cp["n_clusters"],
            base_rate=cp["base_rate"],
            brier=wc.Estimate(value=s["brier"], lo=s["brier_ci"][0], hi=s["brier_ci"][1]),
            brier_b1=cp["models"]["B1"]["brier"], brier_b2=cp["models"]["B2"]["brier"],
            brier_b3=b3["brier"],
            brier_minus_b3=wc.Interval(lo=s["brier_minus_B3_ci"][0], hi=s["brier_minus_B3_ci"][1]),
            log_loss=s["log_loss"], log_loss_b3=b3["log_loss"],
            log_loss_minus_b3=wc.Interval(lo=s["log_loss_minus_B3_ci"][0],
                                          hi=s["log_loss_minus_B3_ci"][1]),
            auc=s["auc"], auc_b3=b3["auc"],
            ece=wc.Estimate(value=s["ece"], lo=s["ece_ci"][0], hi=s["ece_ci"][1]),
            verdict=r["verdicts"][c],
            reliability=_bins(s["reliability"]),
        ))  # fmt: skip
    party = [
        wc.PartyGap(checkpoint=p["checkpoint"], party=p["value"], n_bills=p["n_bills"],
                    observed=p["observed"], gap=p["citl_staged"], gap_b3=p["citl_B3"])
        for p in r["party"]
        if p["group"] == "patron_party"
    ]  # fmt: skip
    # Party has its own table (with B3 beside it); the other subgroups are one table each.
    subgroups = [
        wc.Subgroup(group=b["group"], value=b["value"] == "True", checkpoint=b["checkpoint"],
                    n_bills=b["n_bills"], mean_p=b["mean_p"], observed=b["observed"],
                    gap=b["citl"], brier=b["brier"], flag=b["flag"])
        for b in r["breakdowns"]
        if b["group"] != "patron_party"
    ]  # fmt: skip
    return wc.TestResult(
        session_year=r["fold"], run_utc=attempt["ended_utc"], commit=r["commit"][:7],
        train_years=r["train_years"], checkpoints=out, party=party, subgroups=subgroups,
    )  # fmt: skip


# ---------------------------------------------------------------- the backtest
def backtest(path: Path = BACKTEST_SUMMARY) -> wc.Backtest:
    text = path.read_text()
    mean = []
    for row in _table(_section(text, "Mean over the seven folds")):
        if row["model"] in BACKTEST_MODELS:
            mean.append(wc.BacktestScore(
                checkpoint=row["checkpoint"], model=row["model"], n_bills=int(row["bills"]),
                brier=_ci(row["Brier"]), log_loss=_ci(row["log loss"]), auc=_ci(row["AUC"]),
                brier_skill_vs_b3=_ci(row["Brier skill vs B3"]),
            ))  # fmt: skip
    diffs = [
        wc.BacktestDiff(checkpoint=row["checkpoint"], brier=_ci(row["Brier difference"]),
                        log_loss=_ci(row["log loss difference"]))
        for row in _table(_section(text, "Against B3, the reference"))
    ]  # fmt: skip
    every = _section(text, "Every fold (Brier / log loss)")
    folds = []
    for c in CHECKPOINTS:
        for row in _table(_section(every, c, level=3)):
            folds.append(wc.FoldScore(
                checkpoint=c, fold=int(row["fold"]), labels=row["labels"],
                n_bills=int(row["bills"]), base_rate=float(row["base rate"]),
                brier=float(row["staged"].split(" / ")[0]),
                brier_b3=float(row["B3"].split(" / ")[0]),
            ))  # fmt: skip
    rel = _section(text, "Reliability (staged model, folds pooled)")
    reliability = []
    for c in CHECKPOINTS:
        for row in _table(_section(rel, c, level=3)):
            lo, hi = (float(x) for x in row["bin"].split("-"))
            w = re.match(rf"^\[({_NUM}), ({_NUM})\]$", row["Wilson 95%"])
            if not w:
                raise ReportFormatError(f"Wilson cell {row['Wilson 95%']!r}")
            reliability.append(wc.PooledBin(
                checkpoint=c, lo=lo, hi=hi, n=int(row["bills"]),
                mean_p=float(row["mean forecast"]), observed=float(row["observed"]),
                wilson_lo=float(w[1]), wilson_hi=float(w[2]),
            ))  # fmt: skip
    return wc.Backtest(
        folds_from=min(f.fold for f in folds), folds_to=max(f.fold for f in folds),
        mean=mean, b3_differences=diffs, folds=folds, reliability=reliability,
    )  # fmt: skip


def build(now) -> wc.Scorecard:
    return wc.Scorecard(
        schema_version=wc.SCHEMA_VERSION, generated_at_utc=now,
        test=test_2026(), backtest=backtest(),
    )  # fmt: skip
