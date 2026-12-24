"""The live pipeline's scoring step on the real warehouse (slow; LightGBM; writes data/_local).

The site and the snapshot must say the same thing: the tree is reconciled with the run's rows,
a bill's trajectory is its published points, and the site's 24-hour change equals the
snapshot's delta_24h.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path

import pytest

from pipeline import audit, guard
from pipeline import score as ps

REPO = Path(__file__).resolve().parents[1]
ROOT = REPO / "data" / "_local" / "test_pipeline_score"


@pytest.mark.slow
def test_rehearsal_scores_reconciles_and_matches_the_snapshot(warehouse, monkeypatch):
    pytest.importorskip("lightgbm")
    # The second run claims a session day on today's date. Which stale limit a tree carries
    # also depends on whether tomorrow is a session day (tests/test_score_stale.py checks that
    # against the calendar); here hourly runs are taken to follow, so the test does not depend
    # on the date it runs.
    monkeypatch.setattr(ps, "hourly_until_tomorrow", lambda code, now, session_day: session_day)
    if ROOT.exists():
        shutil.rmtree(ROOT)
    audit_dir, out = ROOT / "audit", ROOT / "run"
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    assert ps.run("rehearsal", audit_dir, out, now=now, session_day=False) == 0
    run = json.loads((out / "scores.json").read_text())
    as_of = dt.date.fromisoformat(run["manifest"]["as_of"])
    open_rows = [r for r in run["scores"] if r["p_law"] is not None]
    assert open_rows and run["manifest"]["model_version"].startswith("rehearsal-")
    with pytest.raises(guard.Refused):  # a rehearsal is never publishable
        guard.check(run, out / "web" / "data", version=None)

    # Yesterday, as published: every open bill 2 points lower.
    yesterday = [r | {"p_law": max(0.01, r["p_law"] - 0.02)} if r["p_law"] else r
                 for r in run["scores"]]  # fmt: skip
    meta = run["manifest"] | {"as_of": str(as_of - dt.timedelta(days=1))}
    audit.write(audit_dir, yesterday, meta, now - dt.timedelta(hours=20))
    out2 = ROOT / "run2"
    assert ps.run("rehearsal", audit_dir, out2, now=now, session_day=True) == 0
    run2 = json.loads((out2 / "scores.json").read_text())
    path = audit.write(audit_dir, run2["scores"], run2["manifest"], now)
    snap = {r["bill_key"]: r for r in audit.read_snapshot(audit_dir, json.loads(path.read_text()))}
    status = json.loads((out2 / "web" / "data" / "status.json").read_text())
    assert status["stale_after_minutes"] == 480  # in session
    for r in open_rows[:20]:
        number = r["bill_key"].split(":")[1]
        page = json.loads((out2 / "web" / "data" / "bills" / f"{number}.json").read_text())
        assert [p["date"] for p in page["trajectory"]] == [str(as_of - dt.timedelta(1)),
                                                            str(as_of)]  # fmt: skip
        assert f"{page['p_law_change_24h']:.6f}" == snap[r["bill_key"]]["delta_24h"]
