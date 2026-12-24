"""Phase 5.4 checks (D-60): freshness with its two-in-a-row rule and the option B exemption,
sanity (bill count drop, big unexplained moves, bad probabilities), lag statistics, issue
sync (one per type, updated in place, closed when clear)."""

from __future__ import annotations

import datetime as dt
import json

import pytest

from pipeline import issues, monitors

UTC = dt.UTC
CFG = {
    "history_max_hours": 30,
    "hourly_max_hours": 3,
    "session_hours_et": [10, 19],
    "max_bill_count_drop": 0.01,
    "big_move": 0.30,
    "max_share_big_moves": 0.02,
    "lag_target_minutes": 90,
    "lag_window_days": 7,
}
NOON_JAN20 = dt.datetime(2027, 1, 20, 17, 17, tzinfo=UTC)  # 12:17 EST, a session day


def fetch(file, lm, status=304):
    return {
        "file": file,
        "status": status,
        "last_modified": lm,
        "source_era": "lis_blob",
        "fetched_at_utc": "2027-01-20T17:07:00Z",
        "session_code": "20271",
    }


FRESH = "Wed, 20 Jan 2027 17:00:00 GMT"
FETCHES = {
    "History": fetch("History", "Wed, 20 Jan 2027 02:00:00 GMT"),
    "Bills": fetch("Bills", FRESH),
    "Docket": fetch("Docket", FRESH),
}


def breaches(fetches, now=NOON_JAN20, session_day=True, option_b=False):
    return monitors.freshness_breaches(
        fetches, now, session_day=session_day, option_b=option_b, cfg=CFG
    )


# ---------------------------------------------------------------- freshness
def test_current_files_breach_nothing():
    assert breaches(FETCHES) == {}


def test_a_stale_hourly_file_breaches_in_session_hours():
    f = FETCHES | {"Bills": fetch("Bills", "Wed, 20 Jan 2027 12:00:00 GMT")}
    assert "5.3 hours" in breaches(f)["Bills"]


def test_a_missing_file_or_header_breaches_on_a_session_day():
    f = FETCHES | {
        "Docket": fetch("Docket", None, status=404),
        "Vote": fetch("Vote", None, status=200),
    }
    b = breaches(f)
    assert b["Docket"] == "not found on LIS" and b["Vote"] == "no Last-Modified header"
    assert breaches({k: v for k, v in FETCHES.items() if k != "History"})["History"] == (
        "not found on LIS"
    )


def test_hourly_files_are_not_checked_overnight_or_before_the_session():
    stale = FETCHES | {"Bills": fetch("Bills", "Tue, 19 Jan 2027 23:00:00 GMT")}
    night = dt.datetime(2027, 1, 20, 8, 17, tzinfo=UTC)  # 03:17 EST
    assert "Bills" not in breaches(stale, now=night)
    dec = dt.datetime(2026, 12, 24, 15, 17, tzinfo=UTC)  # 10:17 EST, before day 1
    assert (
        breaches(stale | {"Docket": fetch("Docket", None, 404)}, now=dec, session_day=False) == {}
    )


def test_the_july_history_file_is_no_alarm_while_option_b_runs():
    """Owner, D-60: before day 1 the stale History must not trip the freshness alarm."""
    july = FETCHES | {"History": fetch("History", "Thu, 30 Jul 2026 01:00:01 GMT")}
    assert "History" in breaches(july)  # on a session day without option B: an alarm
    assert "History" not in breaches(july, option_b=True)
    dec = dt.datetime(2026, 12, 24, 15, 17, tzinfo=UTC)
    assert breaches(july, now=dec, session_day=False, option_b=True) == {}


def test_freshness_opens_an_issue_only_after_two_breaches_in_a_row():
    now = {"Bills": "last modified 5.0 hours ago (limit 3)"}
    assert not monitors.freshness_finding(now, None).active
    assert not monitors.freshness_finding(now, {"Vote": "x"}).active
    f = monitors.freshness_finding(now, {"Bills": "last modified 4.0 hours ago (limit 3)"})
    assert f.active and "Bills.csv" in f.body
    assert not monitors.freshness_finding({}, now).active  # cleared


def test_latest_fetches_reads_lis_files_of_the_session_only(tmp_path):
    path = tmp_path / "m.jsonl"
    lines = [
        fetch("Bills", FRESH) | {"fetched_at_utc": "2027-01-20T16:07:00Z"},
        fetch("Bills", FRESH) | {"fetched_at_utc": "2027-01-20T17:07:00Z", "status": 200},
        fetch("Bills", FRESH) | {"session_code": "20261"},
        {
            "file": "dataset",
            "source_era": "legiscan",
            "session_code": "20271",
            "fetched_at_utc": "2027-01-20T18:00:00Z",
            "last_modified": "2026-12-20",
        },
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in lines))
    got = monitors.latest_fetches("20271", path)
    assert list(got) == ["Bills"] and got["Bills"]["status"] == 200


# ---------------------------------------------------------------- sanity
def run_rows(n=200, p=0.4, version="v1.0.0"):
    rows = [{"bill_key": f"20271:HB{i}", "status": "open", "p_law": p} for i in range(n)]
    return {"scores": rows, "manifest": {"model_version": version}}


HEAD = {"n_rows": 200, "model_version": "v1.0.0", "as_of": "2027-01-19"}
HEAD_ROWS = [{"bill_key": f"20271:HB{i}", "p_law": "0.400000"} for i in range(200)]


def test_sanity_passes_an_ordinary_run():
    assert monitors.sanity_problems(run_rows(), HEAD, HEAD_ROWS, set(), CFG) == []


def test_a_bill_count_drop_over_1_percent_stops_the_run():
    assert monitors.sanity_problems(run_rows(198), HEAD, HEAD_ROWS, set(), CFG) == []
    p = monitors.sanity_problems(run_rows(197), HEAD, HEAD_ROWS, set(), CFG)
    assert p and "fell from 200 to 197" in p[0]


def test_big_moves_without_an_event_stop_the_run_but_explained_ones_do_not():
    run = run_rows()
    for r in run["scores"][:5]:  # 5 of 200 = 2.5% moved 40 points
        r["p_law"] = 0.8
    assert "moved more than 30%" in monitors.sanity_problems(run, HEAD, HEAD_ROWS, set(), CFG)[0]
    explained = {f"20271:HB{i}" for i in range(2)}  # two had a recorded action: 1.5%
    assert monitors.sanity_problems(run, HEAD, HEAD_ROWS, explained, CFG) == []
    new_model = run | {"manifest": {"model_version": "v1.1.0"}}  # scored separately (D-18)
    assert monitors.sanity_problems(new_model, HEAD, HEAD_ROWS, set(), CFG) == []


@pytest.mark.parametrize("bad", [float("nan"), 0.0, 1.0, float("inf")])
def test_a_probability_outside_the_open_interval_stops_the_run(bad):
    run = run_rows()
    run["scores"][3]["p_law"] = bad
    assert "outside (0, 1)" in monitors.sanity_problems(run, None, [], set(), CFG)[0]


def test_an_open_bill_without_a_probability_stops_the_run():
    run = run_rows()
    run["scores"][0]["p_law"] = None
    assert "no probability" in " ".join(monitors.sanity_problems(run, None, [], set(), CFG))


# ---------------------------------------------------------------- lag
def test_lag_stats_over_the_window_with_a_nearest_rank_p95():
    now = dt.datetime(2027, 1, 20, tzinfo=UTC)
    recs = [
        {"at_utc": f"2027-01-{d:02d}T12:00:00Z", "lag_minutes": m}
        for d, m in [(19, 20), (18, 40), (17, 60), (16, 200), (2, 999)]
    ]
    recs.append({"at_utc": "2027-01-19T13:00:00Z", "lag_minutes": None})  # a heartbeat deploy
    s = monitors.lag_stats(recs, now, CFG)
    assert s["n_deploys"] == 4 and s["median_minutes"] == 50 and s["max_minutes"] == 200
    assert s["p95_minutes"] == 200 and s["share_within_target"] == 0.75
    assert monitors.lag_stats([], now, CFG) is None


def test_only_a_deploy_with_newer_lis_data_measures_lag():
    class Store(dict):
        def list_keys(self):
            return set(self)

        def get(self, k):
            return self[k]

        def put_new(self, k, v):
            return self.setdefault(k, v) is v

    store = Store()
    now = dt.datetime(2027, 1, 20, 17, 47, tzinfo=UTC)
    monitors.put_record(
        store,
        monitors.LAG_PREFIX,
        now - dt.timedelta(hours=1),
        {"newest_lis_utc": "2027-01-20T17:00:00Z", "lag_minutes": 30},
    )
    last = monitors.store_records(store, monitors.LAG_PREFIX)[-1]
    assert last["newest_lis_utc"] == "2027-01-20T17:00:00Z"
    assert monitors.newest_lis_change(FETCHES) == dt.datetime(2027, 1, 20, 17, 0, tzinfo=UTC)


# ---------------------------------------------------------------- issues
class FakeGitHub:
    def __init__(self, open_=None):
        self.open = open_ or {}
        self.calls = []

    def open_issues(self, label):
        return self.open.get(label, [])

    def ensure_label(self, name):
        self.labels = [*getattr(self, "labels", []), name]

    def create(self, title, body, labels):
        self.calls.append(("create", labels[1], body))
        return {"number": 7}

    def edit(self, number, **fields):
        self.calls.append(("edit", number, fields))

    def comment(self, number, body):
        self.calls.append(("comment", number, body))


def finding(kind, active):
    return {"type": kind, "active": active, "title": kind, "body": f"{kind} body", "details": {}}


def test_an_active_problem_opens_one_issue_with_its_type_label():
    gh = FakeGitHub()
    done = issues.sync(gh, {"sanity": finding("sanity", True), "_breaches": {}}, "RUN")
    assert done == [("opened", "sanity", 7)]
    assert gh.calls[0][:2] == ("create", "pipeline:sanity") and "RUN" in gh.calls[0][2]


def test_a_continuing_problem_updates_its_issue_in_place():
    gh = FakeGitHub({"pipeline:lis-freshness": [{"number": 3}]})
    issues.sync(gh, {"lis-freshness": finding("lis-freshness", True)})
    assert gh.calls == [("edit", 3, {"body": "lis-freshness body"})]


def test_a_cleared_problem_closes_its_issue_with_a_comment():
    gh = FakeGitHub({"pipeline:forecast-held": [{"number": 5}]})
    issues.sync(gh, {"forecast-held": finding("forecast-held", False)}, "RUN")
    assert gh.calls[0][:2] == ("comment", 5) and "Cleared" in gh.calls[0][2]
    assert gh.calls[1] == ("edit", 5, {"state": "closed", "state_reason": "completed"})


def test_nothing_happens_for_a_clear_type_with_no_issue():
    gh = FakeGitHub()
    assert issues.sync(gh, {"sanity": finding("sanity", False)}) == []


def test_a_rehearsal_files_no_issues():
    dry = issues.DryRun()
    issues.main(["failure", "--failed", "true", "--dry-run"], client=dry)
    assert dry.actions == [("create", "The pipeline run failed")]  # logged, not sent


def test_a_failed_run_opens_and_the_next_good_run_closes_the_failure_issue():
    gh = FakeGitHub()
    issues.sync(gh, issues.failure_finding(True, "RUN1"))
    assert gh.calls[0][:2] == ("create", "pipeline:pipeline-failure")
    gh = FakeGitHub({"pipeline:pipeline-failure": [{"number": 9}]})
    issues.sync(gh, issues.failure_finding(False, "RUN2"))
    assert gh.calls[-1] == ("edit", 9, {"state": "closed", "state_reason": "completed"})


def test_a_new_issue_creates_its_labels_and_names_the_failed_job():
    gh = FakeGitHub()
    issues.sync(gh, issues.failure_finding(True, "RUN", "run: failure; audit: skipped"))
    assert gh.labels == ["pipeline", "pipeline:pipeline-failure"]
    assert "run: failure" in gh.calls[0][2]


def test_option_b_exempts_history_through_its_last_day_even_without_scores():
    """Jan 13-15 are session days inside option B: a held run (no scores) is no History alarm."""
    jan15_night = dt.datetime(2027, 1, 16, 4, 17, tzinfo=UTC)  # 11:17 PM EST Jan 15
    jan16 = dt.datetime(2027, 1, 16, 15, 17, tzinfo=UTC)
    assert monitors.option_b_active("20271", jan15_night, None)
    assert not monitors.option_b_active("20271", jan16, None)
    bills_run = {"manifest": {"as_of_rule": {"source": "bills"}}}
    assert monitors.option_b_active("20271", jan16, bills_run)


# ---------------------------------------------------------------- late actions (D-66)
class _Store(dict):
    def list_keys(self):
        return set(self)

    def get(self, k):
        return self[k]

    def put_new(self, k, v):
        return self.setdefault(k, v) is v


def test_the_late_actions_reach_the_bucket_run_record(tmp_path, monkeypatch):
    """scores.json -> findings.json (run job) -> the bucket's run record (report job)."""
    from pipeline import score

    a = monitors_asof()
    late = score.late_record(
        "20271",
        a,
        late_rows=lambda s, d, t: [
            {"bill_number": "HB2", "chamber": "house", "action": "Passed House",
             "first_written_utc": "2027-01-21T02:30:00Z"}
        ],
    )  # fmt: skip
    assert (late["day"], late["count"], late["late_floor"]) == ("2027-01-20", 1, False)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "scores.json").write_text(
        json.dumps({"manifest": {"as_of": "2027-01-20", "as_of_rule": a.to_json()},
                    "late_actions": late, "scores": []})
    )  # fmt: skip
    monkeypatch.setattr(monitors, "latest_fetches", lambda session: FETCHES)
    store = _Store()
    no_db = str(tmp_path / "no.duckdb")
    assert monitors.main(["findings", "--run-dir", str(run_dir), "--db", no_db],
                         store=store, now=NOON_JAN20) == 0  # fmt: skip
    found = json.loads((run_dir / "findings.json").read_text())
    assert found["_late_actions"] == late
    assert monitors.main(["record", "--run-dir", str(run_dir), "--kind", "run"],
                         store=store, now=NOON_JAN20) == 0  # fmt: skip
    (record,) = monitors.store_records(store, monitors.RUNS_PREFIX)
    assert record["late_actions"]["actions"][0]["bill_number"] == "HB2"


def test_a_run_without_late_actions_records_an_empty_list():
    from pipeline import score

    late = score.late_record("20271", monitors_asof(), late_rows=lambda s, d, t: [])
    assert late["count"] == 0 and late["actions"] == []


def monitors_asof():
    from model import asof

    return asof.AsOf(
        dt.date(2027, 1, 20),
        dt.date(2027, 1, 20),
        "2027-01-21T00:30:00Z",
        override=False,
        publishable=True,
        lag_days=0,
    )
