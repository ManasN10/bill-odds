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
