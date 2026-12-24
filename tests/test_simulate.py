"""The session replay's own helpers (scripts/simulate_session.py, D-67): its clock, its day
plan and the Bills.csv versions it rebuilds for the late-floor guard. The replay itself runs
the pipeline's code and is reported in reports/simulation_2025.md."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import simulate_session as sim  # noqa: E402

from model import asof  # noqa: E402


def test_the_daily_run_is_0617_eastern_on_both_sides_of_the_march_clock_change():
    assert sim.run_time(dt.date(2025, 3, 7)).strftime("%m-%d %H:%M") == "03-08 11:17"  # EST
    assert sim.run_time(dt.date(2025, 3, 9)).strftime("%m-%d %H:%M") == "03-10 10:17"  # EDT


def test_the_plan_covers_the_checkpoints_the_crossover_week_and_the_reconvened_session():
    days = sim.default_days()
    for d in ("2025-01-06", "2025-01-07", "2025-01-12", "2025-02-03", "2025-02-04",
              "2025-02-21", "2025-02-22", "2025-03-09", "2025-03-10", "2025-04-02"):  # fmt: skip
        assert dt.date.fromisoformat(d) in days
    assert days == sorted(set(days)) and max(days) < dt.date(2026, 1, 1)  # never 2026


def _manifest(path: Path, versions: dict[str, dt.datetime]) -> Path:
    path.write_text("".join(
        json.dumps({"file": "Bills", "session_code": sim.SESSION, "status": 200, "sha256": s,
                    "fetched_at_utc": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "last_modified": sim.http_date(t)}) + "\n"
        for s, t in versions.items()))  # fmt: skip
    return path


def test_rebuilt_bills_versions_feed_the_late_floor_guard(tmp_path):
    """An action first shown in a version written after History is late; the same action in
    an evening version written before History is not."""
    day = dt.date(2025, 2, 4)
    parts = tmp_path / "bronze" / f"session_code={sim.SESSION}"
    acts = pl.DataFrame({"bill_id": ["HB1"], "marker": ["house"], "action": ["Passed House"]})
    evening = sim.write_bills_version(parts, day, acts, sim.eastern(day, 18), "evening")
    extra = pl.DataFrame({"bill_id": ["HB2"], "marker": ["senate"], "action": ["Passed Senate"]})
    late_t = sim.eastern(day, 23, 30)
    late = sim.write_bills_version(parts, day, pl.concat([acts, extra]), late_t, "late")
    manifest = _manifest(tmp_path / "m.jsonl", {evening: sim.eastern(day, 18), late: late_t})
    history = sim.eastern(day, 21)
    rows = asof.late_action_rows(sim.SESSION, day, history, manifest=manifest,
                                 bronze=tmp_path / "bronze")  # fmt: skip
    assert [(r["bill_number"], r["chamber"], r["action"]) for r in rows] == [
        ("HB2", "senate", "Passed Senate")
    ]
