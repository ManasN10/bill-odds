"""The 2027 grading code (model/grading.py), written before any 2027 outcome exists.

Proof: the 2025 backtest's forecasts, written as the snapshots the pipeline would have
published, must give back the committed 2025 numbers (`reports/backtest/2025/metrics.json` and
the stage-level table in `reports/backtest/summary.md`). Then fixtures for the cases the real
session will bring: a held day, two model versions, carryovers, incorporated bills, bills
awaiting the record.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

import polars as pl
import pytest

from model import grading as gr
from pipeline import audit

ROOT = Path(__file__).resolve().parents[1]
PREDICTIONS = ROOT / "data" / "_local" / "backtest" / "predictions.parquet"
WAREHOUSE = ROOT / "data" / "warehouse" / "bill_odds.duckdb"
METRICS_2025 = ROOT / "reports" / "backtest" / "2025" / "metrics.json"
SUMMARY = ROOT / "reports" / "backtest" / "summary.md"
needs_backtest = pytest.mark.skipif(
    not (PREDICTIONS.exists() and WAREHOUSE.exists()),
    reason="needs the local backtest predictions and warehouse",
)


# ---------------------------------------------------------------- the 2025 replay
@pytest.fixture(scope="module")
def replay():
    """The 2025 fold as snapshots: one per as-of day, holding the bills with a checkpoint that
    day, with each bill's published fields (P(law) and the stage probabilities not yet reached)."""
    import duckdb

    d = pl.read_parquet(PREDICTIONS).filter(pl.col("fold") == 2025)
    orders = {c: d.filter(pl.col("checkpoint") == c)["bill_key"].to_list() for c in gr.CHECKPOINTS}
    days = {
        c: d.filter(pl.col("checkpoint") == c)["snapshot_date"].unique().item()
        for c in ("launch", "crossover_eve", "adjournment_eve")
    }
    stage = pl.col("current_stage")
    rows = d.unique(["bill_key", "snapshot_date"], keep="first", maintain_order=True).select(
        "bill_key",
        pl.lit("backtest-2025").alias("model_version"),
        pl.col("snapshot_date").alias("as_of"),
        (pl.col("snapshot_date").cast(pl.String) + "T23:00:00Z").alias("generated_at_utc"),
        pl.lit("open").alias("status"),
        stage.cast(pl.Int32),
        pl.col("p_staged").alias("p_law"),
        *[pl.when(stage < j).then(pl.col(f"s{j}")).alias(f"p{j}") for j in range(1, 5)],
    )
    with duckdb.connect(str(WAREHOUSE), read_only=True) as con:
        res = con.sql(
            "SELECT bill_key, resolution_date FROM label_bill_outcome WHERE session_code = '20251'"
        ).pl()
    outcomes = (
        d.unique("bill_key")
        .select(
            "bill_key",
            "enacted",
            "policy_enacted",
            "terminal_class",
            "is_carryover",
            "cluster",
            pl.col("final_stage").alias("stage_reached"),
        )
        .with_columns(pl.lit(None, pl.Boolean).alias("has_committee_at_first"))
        .join(res, on="bill_key", how="left")
    )
    base = d.select(
        "bill_key", "checkpoint", "p_B1", "p_B2", "p_B3", *gr.PARTY_GROUPS,
        pl.lit("backtest-2025").alias("model_version"),
    )  # fmt: skip
    return {"snaps": rows, "outcomes": outcomes, "base": base, "days": days, "orders": orders}


@needs_backtest
def test_the_2025_backtest_as_snapshots_gives_back_the_committed_2025_report(replay):
    """Every number of metrics.json for the forecast and the baselines, exactly: the same rows,
    outcomes, clusters, bootstrap seed and order give the same scores and intervals."""
    got = gr.final(
        replay["snaps"],
        replay["outcomes"],
        replay["base"],
        replay["days"],
        year=2025,
        orders=replay["orders"],
    )
    want = json.loads(METRICS_2025.read_text())["checkpoints"]
    v = got["versions"]["backtest-2025"]
    assert not got["preliminary"] and set(v["checkpoints"]) == set(want)
    for c, w in want.items():
        g = json.loads(json.dumps(v["checkpoints"][c]))  # the same float round trip
        for k in ("n_bills", "n_rows", "n_clusters", "base_rate"):
            assert g[k] == w[k], (c, k)
        for m in gr.GRADED:
            assert g["models"][m] == w["models"][m], (c, m)
    assert v["standing_for_held_days"] == {c: [] for c in replay["days"]}


@needs_backtest
def test_in_bill_order_the_points_are_the_same_and_only_the_resample_differs(replay):
    got = gr.final(replay["snaps"], replay["outcomes"], replay["base"], replay["days"], year=2025)
    want = json.loads(METRICS_2025.read_text())["checkpoints"]
    for c, w in want.items():
        g = got["versions"]["backtest-2025"]["checkpoints"][c]["models"]["staged"]
        for k in ("brier", "log_loss", "auc", "ece", "mean_p"):
            assert g[k] == pytest.approx(w["models"]["staged"][k], abs=1e-12), (c, k)
        assert g["murphy"] == pytest.approx(w["models"]["staged"]["murphy"], abs=1e-12)
        for gb, wb in zip(g["reliability"], w["models"]["staged"]["reliability"], strict=True):
            assert gb == pytest.approx(wb, abs=1e-12), c


def summary_stage_rows() -> dict[tuple[str, str], list[str]]:
    """The 2025 rows of the committed stage-level table: (checkpoint, milestone) -> cells."""
    out = {}
    for line in SUMMARY.read_text().splitlines():
        m = re.match(r"^\| (at_filing|launch) \| (M[12]) \| 2025 \| (.*) \|$", line)
        if m:
            out[(m[1], m[2])] = [c.strip() for c in m[3].split("|")]
    return out


@needs_backtest
def test_the_interim_grade_gives_back_the_committed_2025_stage_level_table(replay):
    rows = gr.interim(replay["snaps"], replay["outcomes"], replay["days"], year=2025)
    want = summary_stage_rows()
    assert len(want) == 4 and len(rows) == 4
    for r in rows:
        n, base, brier, log_loss, auc, ece = want[(r["checkpoint"], r["milestone"])]
        assert (
            str(r["n_bills"]),
            f"{r['base_rate']:.3f}",
            f"{r['brier']:.4f}",
            f"{r['log_loss']:.4f}",
            f"{r['auc']:.3f}",
            f"{r['ece']:.3f}",
        ) == (n, base, brier, log_loss, auc, ece)
        assert r["brier_ci"][0] < r["brier"] < r["brier_ci"][1]


@needs_backtest
def test_read_back_from_a_real_audit_log_the_numbers_hold_to_six_decimals(replay, tmp_path):
    """Through audit.write and load_snapshots, where P(law) is stored to 6 decimals."""
    snaps = replay["snaps"]
    for (day,), part in snaps.sort("as_of").group_by("as_of", maintain_order=True):
        rows = part.drop("model_version", "as_of", "generated_at_utc").to_dicts()
        meta = {"model_version": "v2025.0.0", "session_code": "20251", "as_of": str(day),
                "publishable": True}  # fmt: skip
        audit.write(tmp_path, rows, meta, dt.datetime.combine(day, dt.time(23), dt.UTC))
    loaded = gr.load_snapshots(tmp_path)
    assert loaded.height == snaps.height
    base = replay["base"].with_columns(pl.lit("v2025.0.0").alias("model_version"))
    got = gr.final(loaded, replay["outcomes"], base, replay["days"], year=2025)
    want = json.loads(METRICS_2025.read_text())["checkpoints"]
    for c, w in want.items():
        g = got["versions"]["v2025.0.0"]["checkpoints"][c]
        assert g["n_bills"] == w["n_bills"]
        for k in ("brier", "log_loss", "auc"):
            assert g["models"]["staged"][k] == pytest.approx(w["models"]["staged"][k], abs=2e-6)


# ---------------------------------------------------------------- the cases of a real session
LAUNCH, CROSS, ADJ = dt.date(2027, 1, 12), dt.date(2027, 2, 8), dt.date(2027, 2, 26)
DAYS = {"launch": LAUNCH, "crossover_eve": CROSS, "adjournment_eve": ADJ}


def snap(day, version, rows, hour=23):
    return [
        {
            "bill_key": k,
            "model_version": version,
            "as_of": day,
            "generated_at_utc": f"{day}T{hour:02d}:00:00Z",
            "status": "open",
            "current_stage": 0,
            "p_law": p,
            "p1": 0.6,
            "p2": 0.8,
            "p3": None,
            "p4": None,
        }
        for k, p in rows
    ]


def frame(rows):
    return pl.DataFrame(rows).with_columns(
        pl.col("as_of").cast(pl.Date),
        pl.col("current_stage").cast(pl.Int32),
        *[pl.col(c).cast(pl.Float64) for c in gr.FLOATS],
    )


BILLS = [f"20271:HB{i}" for i in range(1, 9)]


def outcomes(**over):
    base = {
        k: {
            "enacted": i % 2,
            "policy_enacted": i % 2,
            "terminal_class": "failed" if i % 2 == 0 else "enacted",
            "is_carryover": i == 3,
            "cluster": k,
            "stage_reached": i % 3,
            "resolution_date": dt.date(2027, 3, 1),
            "has_committee_at_first": i != 5,
        }
        for i, k in enumerate(BILLS, 1)
    }
    for k, v in over.items():
        base[f"20271:{k}"] |= v
    return pl.DataFrame([{"bill_key": k, **v} for k, v in base.items()])


def baselines(versions=("v1.0.0",), p_b3=0.5):
    return pl.DataFrame(
        [
            {"bill_key": k, "model_version": v, "checkpoint": c, "p_B1": 0.4, "p_B2": 0.45,
             "p_B3": p_b3, "patron_party": "D" if i % 2 else "R", "patron_is_majority": i % 2 == 1}
            for i, k in enumerate(BILLS)
            for v in versions
            for c in gr.CHECKPOINTS
        ]
    )  # fmt: skip


def season(version="v1.0.0", skip=()):
    rows = []
    for day in (dt.date(2026, 12, 20), LAUNCH, CROSS, ADJ):
        if day not in skip:
            rows += snap(day, version, [(k, 0.3 + 0.05 * i) for i, k in enumerate(BILLS)])
    return rows


def test_a_held_checkpoint_day_is_graded_on_the_snapshot_that_stands_for_it():
    snaps = frame(
        season(skip=(CROSS,)) + snap(dt.date(2027, 2, 5), "v1.0.0", [(k, 0.7) for k in BILLS])
    )
    out = outcomes(HB2={"resolution_date": dt.date(2027, 2, 7)})  # decided before the eve
    got = gr.final(snaps, out, baselines(), DAYS)["versions"]["v1.0.0"]
    assert got["standing_for_held_days"]["crossover_eve"] == ["2027-02-05"]
    assert got["checkpoints"]["crossover_eve"]["n_bills"] == 7  # HB2 was no longer open
    assert got["checkpoints"]["crossover_eve"]["models"]["staged"]["mean_p"] == pytest.approx(0.7)


def test_at_filing_takes_each_bills_first_forecast_and_the_days_last_snapshot():
    rows = season() + snap(dt.date(2026, 12, 20), "v1.0.0", [(BILLS[0], 0.9)], hour=10)
    fc = gr.checkpoint_forecasts(frame(rows), "at_filing", None)
    assert fc.filter(pl.col("bill_key") == BILLS[0])["p_law"].item() == pytest.approx(0.3)
    assert fc["as_of"].unique().to_list() == [dt.date(2026, 12, 20)]


def test_bills_awaiting_the_record_are_listed_and_make_the_scorecard_preliminary():
    out = outcomes(
        HB4={
            "enacted": None,
            "policy_enacted": None,
            "terminal_class": "open",
            "resolution_date": None,
        }
    )
    got = gr.final(frame(season()), out, baselines(), DAYS)
    v = got["versions"]["v1.0.0"]
    assert got["preliminary"] and v["unresolved"]["adjournment_eve"] == ["20271:HB4"]
    assert v["checkpoints"]["adjournment_eve"]["n_bills"] == 7


def test_incorporated_bills_count_as_not_enacted_and_have_their_own_views():
    out = outcomes(HB2={"terminal_class": "incorporated", "enacted": 0, "policy_enacted": 1})
    v = gr.final(frame(season()), out, baselines(), DAYS)["versions"]["v1.0.0"]
    assert v["checkpoints"]["launch"]["n_bills"] == 8  # in the primary grade, as 0
    views = {(x["view"], x["checkpoint"]): x for x in v["views"]}
    assert views[("excluding_incorporated", "launch")]["n_bills"] == 7
    assert views[("carryovers_only", "launch")]["n_bills"] == 1
    assert views[("with_committee_at_first_forecast", "at_filing")]["n_bills"] == 7
    assert views[("without_committee_at_first_forecast", "at_filing")]["n_bills"] == 1
    assert ("with_committee_at_first_forecast", "launch") not in views


def test_two_model_versions_are_graded_apart_and_a_new_one_only_after_its_release():
    later = [r for r in season("v1.1.0") if r["as_of"] >= dt.date(2027, 1, 20)]
    snaps = frame(
        season()
        + [r | {"p_law": 0.9} for r in later]
        + snap(dt.date(2027, 1, 20), "v1.1.0", [(k, 0.9) for k in BILLS])
    )
    got = gr.final(snaps, outcomes(), baselines(("v1.0.0", "v1.1.0")), DAYS)["versions"]
    assert set(got) == {"v1.0.0", "v1.1.0"}
    assert set(got["v1.0.0"]["checkpoints"]) == set(gr.CHECKPOINTS)
    # every bill was first forecast by v1.0 before v1.1's release: no at-filing grade for v1.1
    assert set(got["v1.1.0"]["checkpoints"]) == {"crossover_eve", "adjournment_eve"}
    assert got["v1.1.0"]["criteria"] is None  # not every checkpoint: no verdict
    assert got["v1.0.0"]["checkpoints"]["crossover_eve"]["models"]["staged"]["mean_p"] == (
        pytest.approx(0.475)
    )  # its own forecasts, never v1.1's
    assert got["v1.1.0"]["checkpoints"]["crossover_eve"]["models"]["staged"]["mean_p"] == (
        pytest.approx(0.9)
    )


def test_the_criteria_need_every_checkpoint_beaten_and_calibrated_separately():
    def cp(brier, ci, bins):
        return {
            "models": {
                "staged": {"brier": brier, "brier_minus_B3_ci": ci, "reliability": bins},
                "B3": {"brier": 0.2},
            }
        }

    good = [{"n": 60, "mean_p": 0.5, "observed": 0.52}, {"n": 10, "mean_p": 0.9, "observed": 0.2}]
    ok = {c: cp(0.19, [-0.02, -0.001], good) for c in gr.CHECKPOINTS}
    assert gr.criteria(ok)["success"]
    straddles = ok | {"at_filing": cp(0.19, [-0.02, 0.003], good)}
    assert not gr.criteria(straddles)["criterion_1_beats_b3"]["at_filing"]["met"]
    later_ci = ok | {"launch": cp(0.19, [-0.02, 0.003], good)}  # only at_filing needs the CI
    assert gr.criteria(later_ci)["success"]
    off = ok | {
        "adjournment_eve": cp(0.19, [-0.02, -0.01], [{"n": 84, "mean_p": 0.878, "observed": 0.702}])
    }
    c2 = gr.criteria(off)["criterion_2_calibrated"]
    assert not c2["adjournment_eve"]["met"] and len(c2["adjournment_eve"]["bins_off"]) == 1


def test_checkpoint_days_come_from_the_calendar():
    dates = {
        "day_1": dt.date(2027, 1, 13),
        "crossover": dt.date(2027, 2, 9),
        "adjournment_sine_die": dt.date(2027, 2, 27),
    }
    assert gr.checkpoint_days(dates) == DAYS


def test_a_missing_baseline_stops_the_grade():
    base = baselines().filter(pl.col("bill_key") != BILLS[0])
    with pytest.raises(ValueError, match="no baseline forecast"):
        gr.final(frame(season()), outcomes(), base, DAYS)


@pytest.mark.skipif(not WAREHOUSE.exists(), reason="needs the local warehouse")
def test_live_baselines_give_every_graded_2027_bill_all_three_baselines():
    """The grading CLI's baselines run end to end on the real warehouse: each graded bill of a
    checkpoint gets B1-B3 from its own live row of that day, as probabilities."""
    import duckdb

    with duckdb.connect(str(WAREHOUSE), read_only=True) as con:
        day = con.execute(
            "SELECT max(snapshot_date) FROM feat_bill_day WHERE bill_key LIKE '20271:%'"
        ).fetchall()[0][0]
        keys = [
            r[0]
            for r in con.sql(
                "SELECT bill_key FROM feat_bill_day WHERE bill_key LIKE '20271:%' "
                "AND snapshot_date = $d ORDER BY bill_key LIMIT 10",
                params={"d": day},
            ).fetchall()
        ]
        snaps = pl.DataFrame(
            {
                "bill_key": keys,
                "model_version": "v-test",
                "as_of": [day] * len(keys),
                "generated_at_utc": "2027-01-12T23:00:00Z",
                "status": "open",
                "current_stage": [0] * len(keys),
                "p_law": [0.5] * len(keys),
            }
        )
        out = gr.live_baselines(con, snaps, {"launch": day})
        # B3 conditions on the stage the snapshot published, not the warehouse's
        later = gr.live_baselines(con, snaps.with_columns(pl.lit(2).alias("current_stage")), {})
        # a pre-day-1 as-of day with no spine row of its own takes the latest row before it
        next_day = snaps.with_columns(pl.lit(day + dt.timedelta(days=1)).alias("as_of"))
        off_spine = gr.live_baselines(con, next_day, {})
    assert keys
    for c in ("at_filing", "launch"):
        rows = out.filter(pl.col("checkpoint") == c)
        assert sorted(rows["bill_key"]) == sorted(keys)
        for b in ("p_B1", "p_B2", "p_B3"):
            assert rows[b].is_between(0, 1, closed="none").all()
    assert out.filter(pl.col("checkpoint") == "crossover_eve").is_empty()
    first = out.filter(pl.col("checkpoint") == "at_filing").sort("bill_key")
    assert not first["p_B3"].equals(later.sort("bill_key")["p_B3"])
    assert sorted(off_spine["bill_key"]) == sorted(keys)
    assert {"patron_party", "patron_is_majority", "model_version"} <= set(out.columns)


def test_a_later_version_is_graded_at_filing_only_on_bills_first_forecast_after_its_release():
    """A bill filed after v1.1's release is in v1.1's at-filing grade; one first forecast by
    v1.0 earlier is not, even though v1.1 also forecast it (pre-registration section 6)."""
    rel = dt.date(2027, 1, 20)
    snaps = frame(
        snap(dt.date(2026, 12, 20), "v1.0.0", [(k, 0.3) for k in BILLS[:6]])
        + snap(rel, "v1.1.0", [(k, 0.4) for k in BILLS])  # HB7, HB8 first appear here
    )
    fc = gr.graded_forecasts(snaps, "v1.1.0", "at_filing", None)
    assert sorted(fc["bill_key"]) == BILLS[6:]
    assert gr.graded_forecasts(snaps, "v1.0.0", "at_filing", None).height == 6


def test_baselines_join_per_version_and_a_duplicate_baseline_stops_the_grade():
    """Each version's rows take that version's baseline row (its own standing day), and a
    second baseline row for one graded forecast is an error, never a silent doubling."""
    later = [r for r in season("v1.1.0") if r["as_of"] >= dt.date(2027, 1, 20)]
    snaps = frame(season() + [r | {"p_law": 0.9} for r in later])
    base = pl.concat([baselines(("v1.0.0",), 0.5), baselines(("v1.1.0",), 0.2)])
    got = gr.final(snaps, outcomes(), base, DAYS)["versions"]
    assert got["v1.0.0"]["checkpoints"]["crossover_eve"]["n_bills"] == 8
    assert got["v1.1.0"]["checkpoints"]["crossover_eve"]["n_bills"] == 8
    assert got["v1.0.0"]["checkpoints"]["crossover_eve"]["models"]["B3"]["mean_p"] == (
        pytest.approx(0.5)
    )
    assert got["v1.1.0"]["checkpoints"]["crossover_eve"]["models"]["B3"]["mean_p"] == (
        pytest.approx(0.2)
    )
    with pytest.raises(ValueError, match="more than one baseline row"):
        gr.final(frame(season()), outcomes(), pl.concat([baselines(), baselines()]), DAYS)


def test_the_party_check_reports_calibration_in_the_large_by_group_next_to_b3():
    v = gr.final(frame(season()), outcomes(), baselines(), DAYS)["versions"]["v1.0.0"]
    rows = [r for r in v["by_party"] if r["checkpoint"] == "launch"]
    assert {(r["group"], r["value"]) for r in rows} == {
        ("patron_party", "D"), ("patron_party", "R"),
        ("patron_is_majority", "True"), ("patron_is_majority", "False"),
    }  # fmt: skip
    d = next(r for r in rows if r["value"] == "D")
    # D bills are HB2, HB4, HB6, HB8 (odd index): outcomes i % 2 with i = 2, 4, 6, 8 -> 0
    assert d["n_bills"] == 4 and d["observed"] == 0
    assert d["citl_B3"] == pytest.approx(0.5) and d["flag"]


@needs_backtest
def test_the_party_check_gives_back_the_committed_2025_fold_rows(replay):
    """The by-party rows equal the backtest's "Political groups, fold by fold" rows for 2025."""
    v = gr.final(replay["snaps"], replay["outcomes"], replay["base"], replay["days"],
                 year=2025)["versions"]["backtest-2025"]  # fmt: skip
    got = {(r["checkpoint"], r["group"], r["value"]): r for r in v["by_party"]}
    n = 0
    for line in SUMMARY.read_text().splitlines():
        m = re.match(
            r"^\| (\w+) \| (patron_party|patron_is_majority) \| (\w+) \| 2025 \| (\d+) \| "
            r"([\d.]+) \| ([-\d.]+)(?: \*\*flagged\*\*)? \| ([-\d.]+) \|$",
            line,
        )
        if not m:
            continue
        c, g, value, bills, observed, staged, b3 = m.groups()
        r = got[(c, g, value)]
        assert r["n_bills"] == int(bills)
        assert f"{r['observed']:.3f}" == observed
        assert f"{r['citl_staged']:.3f}" == staged and f"{r['citl_B3']:.3f}" == b3
        n += 1
    assert n >= 12  # 3 checkpoints x (2 parties + 2 majority values)


def test_rehearsal_and_unpublishable_manifests_are_not_graded(tmp_path):
    rows = [{"bill_key": "20271:HB1", "status": "open", "current_stage": 0, "p_law": 0.4,
             "p1": 0.6, "p2": 0.8, "p3": None, "p4": None}]  # fmt: skip
    t = dt.datetime(2027, 1, 12, 23, tzinfo=dt.UTC)
    base = {"session_code": "20271", "as_of": "2027-01-12"}
    audit.write(
        tmp_path, rows, base | {"model_version": "rehearsal-abc123", "publishable": False}, t
    )
    with pytest.raises(ValueError, match="holds no snapshot"):
        gr.load_snapshots(tmp_path)
    rows[0]["p_law"] = 0.5
    audit.write(tmp_path, rows, base | {"model_version": "v1.0.0", "publishable": True},
                t + dt.timedelta(hours=1))  # fmt: skip
    got = gr.load_snapshots(tmp_path)
    assert got["model_version"].unique().to_list() == ["v1.0.0"]


def test_the_interim_grade_waits_until_history_covers_the_day_after_crossover(
    monkeypatch, tmp_path
):
    from model import asof as asof_rule
    from model import score_live

    dates = {"day_1": dt.date(2027, 1, 13), "crossover": dt.date(2027, 2, 9),
             "adjournment_sine_die": dt.date(2027, 2, 27)}  # fmt: skip
    monkeypatch.setattr(score_live, "live_session_code", lambda: "20271")
    monkeypatch.setattr(asof_rule, "calendar_dates", lambda s: dates)
    monkeypatch.setattr(gr, "history_cover", lambda s: dates["crossover"])
    called = []
    monkeypatch.setattr(gr, "load_snapshots", lambda d: called.append(d))
    assert gr.main(["interim", "--audit-dir", str(tmp_path)]) == 2
    assert not called  # refused before reading anything


def test_a_bill_past_the_governors_deadline_with_no_record_is_not_graded_as_a_miss():
    """The label calls it failed at the deadline; the site shows it as awaiting the record,
    because a bill the governor does not act on becomes law (D-56). Grading must agree: no
    outcome yet, so the grade stays preliminary (the launch audit, D-67)."""
    import duckdb

    con = duckdb.connect()
    con.execute("""CREATE TABLE label_bill_outcome AS SELECT * FROM (VALUES
        ('20271:HB1', '20271', false, 'failed', DATE '2027-03-29', 'deadline_passed',
         'governor', 0, 0),
        ('20271:HB2', '20271', false, 'failed', DATE '2027-02-09', 'deadline_passed',
         'origin_chamber', 0, 0),
        ('20271:HB3', '20271', false, 'enacted', DATE '2027-03-20', 'chapter', NULL, 1, 1),
        ('20271:HB4', '20271', false, 'open', NULL, NULL, NULL, NULL, NULL)
        ) t(bill_key, session_code, is_carryover, terminal_class, resolution_date,
            resolution_reason, death_stage, enacted, policy_enacted)""")
    con.execute("""CREATE TABLE dim_bill AS SELECT bill_key, NULL::VARCHAR AS companion_group_id
                   FROM label_bill_outcome""")
    con.execute("""CREATE TABLE fact_bill_event (bill_key VARCHAR, event_date DATE,
                   milestone VARCHAR)""")
    got = gr.official_outcomes(con, "20271", dt.date(2027, 4, 1), Path("/nonexistent"), {})
    rows = {r["bill_key"]: (r["enacted"], r["policy_enacted"]) for r in got.iter_rows(named=True)}
    assert rows == {"20271:HB1": (None, None), "20271:HB2": (0, 0), "20271:HB3": (1, 1),
                    "20271:HB4": (None, None)}  # fmt: skip
