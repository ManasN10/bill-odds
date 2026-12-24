"""Statistics of the A/B test exp-why-card-position-v1 (D-14, D-64; docs/EXPERIMENT_PLAN.md).

    uv run python -m model.experiment power                 # the power table
    uv run python -m model.experiment readout events.csv    # a readout from a PostHog export

Three pieces, all fixed before any visitor is assigned:

- **Power** (`n_per_arm`, `mde`). The classical two-sided test of two proportions at alpha 0.05
  and power 0.80, with the pooled variance under the null and the unpooled variance under the
  alternative (Fleiss's formula without continuity correction):
      n = (z_{1-a/2} sqrt(2 pbar (1 - pbar)) + z_{power} sqrt(p1 q1 + p2 q2))^2 / (p2 - p1)^2.
  It sizes the test; the decision itself is Bayesian.
- **Sample-ratio mismatch** (`srm`). If visitors are split 50/50, the assignment counts follow a
  binomial; a chi-square test with one degree of freedom flags a broken split (p < 0.001), and
  then no result is trusted: a broken split usually means some visitors were lost or double-
  counted in one arm, which biases everything after it.
- **The Bayesian decision** (`posterior`, `decide`). Each arm's conversion rate gets a Beta(1, 1)
  prior, so its posterior is Beta(1 + conversions, 1 + non-conversions). From 200,000 draws:
  P(B > A), and the expected loss of shipping B, E[max(pA - pB, 0)], the conversion we would give
  up on average if B is in fact worse. Ship B only if P(B > A) >= 95% and the expected loss is
  under 0.5 points; otherwise the result is reported as inconclusive, with its posterior.
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import polars as pl

EXPERIMENT_KEY = "exp-why-card-position-v1"
ALPHA, POWER = 0.05, 0.80
SHIP_PROB, MAX_LOSS = 0.95, 0.005
SRM_P = 0.001
SEED = 20270113
DRAWS = 200_000
BASE_RATE = 0.05  # D-14's planning assumption for follow-form submissions per exposed visitor
_Z = NormalDist()


def n_per_arm(p1: float, p2: float, alpha: float = ALPHA, power: float = POWER) -> int:
    """Visitors needed in each arm to detect p1 -> p2 (two-sided), rounded up."""
    za, zb = _Z.inv_cdf(1 - alpha / 2), _Z.inv_cdf(power)
    pbar = (p1 + p2) / 2
    num = za * math.sqrt(2 * pbar * (1 - pbar)) + zb * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))
    return math.ceil(num**2 / (p2 - p1) ** 2)


def mde(n: int, p1: float = BASE_RATE, alpha: float = ALPHA, power: float = POWER) -> float:
    """The smallest p2 > p1 that n visitors per arm detect at this power (bisection on the
    unrounded formula, so the answer does not jump with the ceiling)."""

    def needed(p2: float) -> float:
        za, zb = _Z.inv_cdf(1 - alpha / 2), _Z.inv_cdf(power)
        pbar = (p1 + p2) / 2
        num = za * math.sqrt(2 * pbar * (1 - pbar)) + zb * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))
        return num**2 / (p2 - p1) ** 2

    lo, hi = p1 + 1e-9, 0.999
    for _ in range(100):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if needed(mid) > n else (lo, mid)
    return hi


def srm(n_control: int, n_test: int, share_test: float = 0.5) -> dict:
    """Chi-square test (1 df) of the assignment counts against the planned split."""
    n = n_control + n_test
    expected = (n * (1 - share_test), n * share_test)
    chi2 = sum((o - e) ** 2 / e for o, e in zip((n_control, n_test), expected, strict=True))
    p = math.erfc(math.sqrt(chi2 / 2))  # the chi-square(1) survival function
    return {"chi2": chi2, "p": p, "mismatch": p < SRM_P}


def posterior(
    conv_a: int, n_a: int, conv_b: int, n_b: int, *, draws: int = DRAWS, seed: int = SEED
) -> dict:
    """Beta(1, 1) posteriors of both arms, compared by Monte Carlo with a fixed seed."""
    rng = np.random.default_rng(seed)
    a = rng.beta(1 + conv_a, 1 + n_a - conv_a, draws)
    b = rng.beta(1 + conv_b, 1 + n_b - conv_b, draws)
    diff = b - a
    return {
        "mean_a": float(a.mean()),
        "mean_b": float(b.mean()),
        "p_b_better": float((diff > 0).mean()),
        "loss_ship_b": float(np.maximum(-diff, 0).mean()),
        "loss_keep_a": float(np.maximum(diff, 0).mean()),
        "diff_ci95": [float(np.quantile(diff, 0.025)), float(np.quantile(diff, 0.975))],
    }


def decide(split: dict, post: dict) -> str:
    """The pre-registered rule. A broken split overrides everything."""
    if split["mismatch"]:
        return "invalid: sample ratio mismatch"
    if post["p_b_better"] >= SHIP_PROB and post["loss_ship_b"] < MAX_LOSS:
        return "ship test"
    return "inconclusive"


VISITOR_COLUMNS = (
    "visitor_id",
    "variant",
    "exposed",
    "submitted",
    "confirmed",
    "why_viewed",
    "bounced_10s",
    "internal",
    "is_bot",
)


def from_events(events: pl.DataFrame) -> pl.DataFrame:
    """One row per visitor from a PostHog event export (columns distinct_id, event, timestamp,
    and the properties `$feature_flag`, `$feature_flag_response`, and optionally `internal` and
    `is_bot`). posthog-js already drops the events of browsers it recognizes as bots, so an
    export without `is_bot` (or without `internal`, if no device was marked) reads as false.
    A visitor's variant is the response of its first exposure to this experiment."""
    for optional in ("internal", "is_bot"):
        if optional not in events.columns:
            events = events.with_columns(pl.lit(None, pl.Boolean).alias(optional))
    e = events.with_columns(
        pl.col("internal").fill_null(False).cast(pl.Boolean),
        pl.col("is_bot").fill_null(False).cast(pl.Boolean),
    ).sort("distinct_id", "timestamp")
    exp = e.filter(
        (pl.col("event") == "$feature_flag_called") & (pl.col("$feature_flag") == EXPERIMENT_KEY)
    )
    first = exp.group_by("distinct_id", maintain_order=True).agg(
        pl.col("$feature_flag_response").first().alias("variant"),
        pl.col("$feature_flag_response").n_unique().alias("n_variants"),
    )
    if first.filter(pl.col("n_variants") > 1).height:
        raise ValueError("a visitor was exposed to both variants: the assignment is broken")
    has = lambda name: (pl.col("event") == name).any()  # noqa: E731
    per = e.group_by("distinct_id").agg(
        has("follow_form_submitted").alias("submitted"),
        has("follow_confirmed").alias("confirmed"),
        has("why_card_viewed").alias("why_viewed"),
        (~has("bill_dwell_10s") & ((pl.col("event") == "$pageview").sum() <= 1)).alias(
            "bounced_10s"
        ),
        pl.col("internal").any(),
        pl.col("is_bot").any(),
    )
    return (
        first.drop("n_variants")
        .join(per, on="distinct_id", how="left")
        .with_columns(pl.lit(True).alias("exposed"))
        .rename({"distinct_id": "visitor_id"})
        .select(VISITOR_COLUMNS)
    )


def readout(visitors: pl.DataFrame, *, draws: int = DRAWS, seed: int = SEED) -> dict:
    """The readout of the plan: exclusions, the split check, the primary metric's posterior and
    decision, and the secondary and guardrail rates by variant."""
    n_all = visitors.height
    v = visitors.filter(pl.col("exposed") & ~pl.col("internal") & ~pl.col("is_bot"))
    arms = {}
    for name in ("control", "test"):
        a = v.filter(pl.col("variant") == name)
        n = a.height
        rate = lambda c: float(a[c].mean()) if n else None  # noqa: E731, B023
        arms[name] = {
            "n": n,
            "submitted": int(a["submitted"].sum()),
            "submit_rate": rate("submitted"),
            "confirm_rate": rate("confirmed"),
            "why_viewed_rate": rate("why_viewed"),
            "bounce_10s_rate": rate("bounced_10s"),
        }
    split = srm(arms["control"]["n"], arms["test"]["n"])
    post = posterior(
        arms["control"]["submitted"],
        arms["control"]["n"],
        arms["test"]["submitted"],
        arms["test"]["n"],
        draws=draws,
        seed=seed,
    )
    return {
        "experiment": EXPERIMENT_KEY,
        "n_visitors": n_all,
        "n_excluded": n_all - v.height,
        "arms": arms,
        "srm": split,
        "posterior": post,
        "decision": decide(split, post),
    }


def render(r: dict) -> str:
    """The readout template, filled in."""
    pct = lambda x: "n/a" if x is None else f"{100 * x:.1f}%"  # noqa: E731
    c, t, p = r["arms"]["control"], r["arms"]["test"], r["posterior"]
    lo, hi = p["diff_ci95"]
    rows = [
        ("Exposed visitors", f"{c['n']:,}", f"{t['n']:,}"),
        ("Follow form submitted (primary)", pct(c["submit_rate"]), pct(t["submit_rate"])),
        ("Follow confirmed", pct(c["confirm_rate"]), pct(t["confirm_rate"])),
        ("Why card viewed", pct(c["why_viewed_rate"]), pct(t["why_viewed_rate"])),
        ("Bounced within 10 s (guardrail)", pct(c["bounce_10s_rate"]), pct(t["bounce_10s_rate"])),
    ]
    table = "\n".join(f"| {a} | {b} | {d} |" for a, b, d in rows)
    split = r["srm"]
    verdict = "MISMATCH" if split["mismatch"] else "no mismatch"
    notes = [
        f"- Visitors in the export: {r['n_visitors']:,}; excluded (not exposed, internal or "
        f"bots): {r['n_excluded']:,}.",
        f"- Split check: chi-square {split['chi2']:.2f}, p = {split['p']:.4g} ({verdict}).",
        f"- P(test > control) = {p['p_b_better']:.3f}. Expected loss of shipping the test: "
        f"{100 * p['loss_ship_b']:.2f} points.",
        f"- Difference in submission rate (test minus control), 95% credible interval: "
        f"{100 * lo:+.2f} to {100 * hi:+.2f} points.",
        "- Guardrails read separately: the unsubscribe rate by variant (from "
        "`subscribers.experiment_variant`) and the bill pages' LCP (`web_vital_lcp`).",
    ]
    return (
        f"# Readout: {r['experiment']}\n\n**Decision: {r['decision']}.** (Rule: ship the open "
        "card only if P(test > control) >= 95% and the expected loss of shipping it is under 0.5 "
        "points; a sample-ratio mismatch voids the result.)\n\n"
        "| | Control (collapsed) | Test (open card) |\n|---|---|---|\n"
        f"{table}\n\n" + "\n".join(notes) + "\n"
    )


def power_table(base: float = BASE_RATE) -> str:
    rows = [
        f"| {n:,} | {100 * base:.1f}% -> {100 * mde(n, base):.1f}% |"
        for n in (300, 500, 1000, 1500, 2500)
    ]
    head = f"Visitors per arm needed for {100 * base:.0f}% -> 7.5%: {n_per_arm(base, 0.075):,}\n\n"
    return (
        head
        + "| Visitors per arm | Smallest detectable lift (alpha 0.05, power 0.80) |\n|---|---|\n"
        + "\n".join(rows)
        + "\n"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="model.experiment", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("power")
    r = sub.add_parser("readout")
    r.add_argument("events", type=Path, help="a PostHog event export (CSV)")
    r.add_argument("--out", type=Path, default=Path("data/_local/experiment"))
    args = ap.parse_args(argv)
    if args.cmd == "power":
        sys.stdout.write(power_table())
        return 0
    result = readout(from_events(pl.read_csv(args.events, try_parse_dates=True)))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "readout.md").write_text(render(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
