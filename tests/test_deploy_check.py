"""A deploy counts only when the public site serves this run's files (D-60): a failed or stale
deploy fails the run, leaves no deploy marker, and the next run deploys again."""

from __future__ import annotations

import json

import pytest

from pipeline import deploy


class R:
    def __init__(self, code, body):
        self.status_code, self._body = code, body

    def json(self):
        return self._body


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "status.json").write_text(json.dumps({"generated_at_utc": "2027-01-20T17:20:00Z"}))
    (tmp_path / "meta.json").write_text(json.dumps({"model_version": "v1.0.0"}))
    return tmp_path


def site(answers):
    """Serve status/meta from a list of (status_time, model) answers, one per attempt."""
    calls = []

    def get(url):
        calls.append(url)
        i = (len(calls) - 1) // 2
        t, v = answers[min(i, len(answers) - 1)]
        if t is None:
            return R(502, {})
        return R(200, {"generated_at_utc": t}) if "status" in url else R(200, {"model_version": v})

    return get, calls


def test_live_once_the_site_serves_this_runs_files(tree):
    get, calls = site([("2027-01-20T16:20:00Z", "v1.0.0"), ("2027-01-20T17:20:00Z", "v1.0.0")])
    out = deploy.check_live("https://x.org", tree, get=get, sleep=lambda s: 0, tag="r-")
    assert out["generated_at_utc"] == "2027-01-20T17:20:00Z"
    assert calls[0] == "https://x.org/data/status.json?v=r-0"  # cache-busting query


def test_a_deploy_that_never_goes_live_fails_the_run(tree):
    get, _ = site([("2027-01-20T16:20:00Z", "v1.0.0")])
    with pytest.raises(deploy.NotLive, match="still serves"):
        deploy.check_live("https://x.org", tree, get=get, sleep=lambda s: 0, tries=3)


def test_errors_and_another_model_count_as_not_live(tree):
    get, _ = site([(None, None), ("2027-01-20T17:20:00Z", "baseline2")])
    with pytest.raises(deploy.NotLive):
        deploy.check_live("https://x.org", tree, get=get, sleep=lambda s: 0, tries=3)


# --- Before a deploy: never older than what is live or on the record (P2, D-71) -------------
# GitHub can re-run the deploy job of an old run while its artifact lasts. These pin that such
# a re-run refuses instead of putting older forecasts back on the site.


def live_status(code: int, generated: str | None = None):
    calls = []

    def get(url):
        calls.append(url)
        return R(code, {"generated_at_utc": generated} if generated else {})

    return get, calls


def audit_log(tmp_path, *stamps: str):
    """An audit-log folder whose manifests carry these generation times."""
    folder = tmp_path / "audit" / "manifests"
    folder.mkdir(parents=True)
    for s in stamps:
        name = s.replace("-", "").replace(":", "")
        (folder / f"{name}.json").write_text(json.dumps({"generated_at_utc": s}))
    return tmp_path / "audit"


def newest(tree, audit_dir, get):
    return deploy.check_newest(tree, audit_dir, "https://x.org", get=get, sleep=lambda s: 0)


def test_an_old_runs_deploy_refuses_when_the_site_serves_newer_forecasts(tree, tmp_path):
    """The rerun that caused P2: run B (unchanged forecasts, no new snapshot) went live after
    run A; re-running A's deploy would have put A back."""
    get, _ = live_status(200, "2027-01-20T18:20:00Z")
    with pytest.raises(
        deploy.NotNewest, match="already serves forecasts generated at 2027-01-20T18:20"
    ):
        newest(tree, audit_log(tmp_path, "2027-01-20T17:20:00Z"), get)


def test_an_old_runs_deploy_refuses_when_the_audit_log_holds_newer_forecasts(tree, tmp_path):
    """A newer run pushed its snapshot but its own deploy failed: the site still shows
    something older, but the record already has newer forecasts."""
    get, _ = live_status(200, "2027-01-20T16:20:00Z")
    audit_dir = audit_log(tmp_path, "2027-01-20T17:20:00Z", "2027-01-20T19:20:00Z")
    with pytest.raises(deploy.NotNewest, match="audit log already holds"):
        newest(tree, audit_dir, get)


def test_the_newest_run_deploys_and_a_retry_of_the_same_run_is_allowed(tree, tmp_path):
    older, _ = live_status(200, "2027-01-20T16:20:00Z")
    seen = newest(tree, audit_log(tmp_path, "2027-01-20T17:20:00Z"), older)
    assert seen["ours"].isoformat() == "2027-01-20T17:20:00+00:00"
    # the same run's deploy re-run after it did go live: equal times, still allowed
    same, _ = live_status(200, "2027-01-20T17:20:00Z")
    newest(tree, tmp_path / "audit", same)


def test_nothing_live_yet_and_an_empty_audit_log_allow_the_first_deploy(tree, tmp_path):
    get, calls = live_status(404)
    seen = newest(tree, tmp_path / "no-audit", get)
    assert seen["live"] is None and seen["recorded"] is None
    assert len(calls) == 1


def test_a_live_site_that_cannot_be_read_falls_back_to_the_audit_log(tree, tmp_path):
    """An outage or a broken deploy must not stop the deploy that repairs it, but the audit log
    still refuses an old run (it alone keeps older forecasts off the site)."""
    get, calls = live_status(502)
    seen = deploy.check_newest(tree, tmp_path / "no-audit", "https://x.org", get=get,
                               sleep=lambda s: 0, tries=3)  # fmt: skip
    assert len(calls) == 3 and seen["live_read"] is False and seen["live"] is None
    audit_dir = audit_log(tmp_path, "2027-01-20T19:20:00Z")
    with pytest.raises(deploy.NotNewest, match="audit log already holds"):
        deploy.check_newest(tree, audit_dir, "https://x.org", get=get, sleep=lambda s: 0, tries=3)
