"""The live pipeline's workflow keeps its safety properties (D-60): a rehearsal cannot deploy,
push the audit log, attest, file issues or ping the dead-man's switch; secrets reach only the
steps that use them; the snapshot is pushed and attested before the site changes; one run at
a time."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "pipeline.yml"


@pytest.fixture(scope="module")
def wf():
    # PyYAML reads the bare key `on` as True
    return yaml.safe_load(WORKFLOW.read_text())


def step_names(job):
    return [s.get("name") or s.get("uses", "") for s in job["steps"]]


def secrets_in(obj) -> set[str]:
    text = yaml.safe_dump(obj)
    return {
        w.split(".")[1].split(" ")[0].rstrip("}")
        for w in text.split("${{ ")
        if w.startswith("secrets.")
    }


def test_manual_runs_rehearse_unless_publish_is_ticked(wf):
    publish = wf[True]["workflow_dispatch"]["inputs"]["publish"]
    assert publish["type"] == "boolean" and publish["default"] is False


def test_one_run_at_a_time_and_never_cut_off(wf):
    assert wf["concurrency"] == {"group": "pipeline", "cancel-in-progress": False}
    assert wf["permissions"] == {}


def test_only_a_publishing_run_with_scores_reaches_the_publish_job(wf):
    cond = wf["jobs"]["publish"]["if"]
    assert "needs.run.outputs.mode == 'publish'" in cond and "scored == 'true'" in cond
    assert wf["jobs"]["publish"]["environment"] == "production"


def test_the_run_job_can_read_only_and_holds_no_deploy_or_ping_secret(wf):
    run = wf["jobs"]["run"]
    assert run["permissions"] == {"contents": "read"}
    assert "env" not in run  # no job-wide secrets: npm ci runs third-party scripts
    assert not secrets_in(run) & {
        "VERCEL_TOKEN",
        "VERCEL_ORG_ID",
        "VERCEL_PROJECT_ID",
        "HEALTHCHECKS_PING_URL",
    }
    audit = next(s for s in run["steps"] if s.get("name", "").startswith("Audit-log snapshot"))
    assert "--no-push" in audit["run"]


def test_the_build_steps_never_see_a_secret(wf):
    for job in wf["jobs"].values():
        for step in job["steps"]:
            if "npm ci" in step.get("run", "") or "build --prod" in step.get("run", ""):
                assert not secrets_in(step), step["name"]


def test_vercel_and_attestation_live_only_in_the_publish_job(wf):
    for name, job in wf["jobs"].items():
        text = yaml.safe_dump(job)
        if name != "publish":
            assert "VERCEL_TOKEN" not in text and "attest-build-provenance" not in text
            assert "deploy --prebuilt" not in text


def test_the_snapshot_is_pushed_and_attested_before_the_site_changes(wf):
    names = step_names(wf["jobs"]["publish"])
    first = names.index("Only the frozen model's forecast may publish")
    push = names.index("Write and push the snapshot (never forced)")
    attest = next(i for i, n in enumerate(names) if "attest-build-provenance" in n)
    deploy = names.index("Deploy to production")
    live = names.index("The live site serves this run's files")
    mark = names.index("Record the deploy, its lag and the day's run")
    assert first < push < attest < deploy < live < mark


def test_only_the_audit_checkout_keeps_its_token(wf):
    kept = []
    for name, job in wf["jobs"].items():
        for step in job["steps"]:
            checkout = step.get("uses", "").startswith("actions/checkout@")
            if checkout and step.get("with", {}).get("persist-credentials") is not False:
                kept.append((name, step["with"].get("ref")))
    assert kept == [("publish", "audit-log")]


def test_issues_and_the_dead_mans_switch_act_only_for_live_runs(wf):
    report = wf["jobs"]["report"]
    assert report["if"] == "always()"
    issues = next(s for s in report["steps"] if s.get("name", "").startswith("Issues"))
    assert issues["env"]["GITHUB_TOKEN"] == (
        "${{ needs.run.outputs.live == 'true' && github.token || '' }}"
    )
    assert "--dry-run" in issues["run"]
    ping = next(s for s in report["steps"] if s.get("name", "").startswith("Dead-man"))
    assert ping["if"] == "needs.run.outputs.live == 'true'"
    assert secrets_in(report) <= {
        "HEALTHCHECKS_PING_URL",
        "R2_ACCOUNT_ID",
        "R2_ACCESS_KEY_ID",
        "R2_SECRET_ACCESS_KEY",
        "R2_BUCKET",
    }


def test_every_action_is_pinned_to_a_commit(wf):
    for job in wf["jobs"].values():
        for step in job["steps"]:
            if "uses" in step:
                ref = step["uses"].split("@")[1]
                assert len(ref) == 40 and all(c in "0123456789abcdef" for c in ref), step["uses"]


def test_a_failed_ingest_still_saves_the_archive_and_reports_a_failure(wf):
    """A schema change (ingest exit 2) or a missing required file (exit 3) fails the run job;
    what was fetched is still pushed to the bucket, and the report job opens the failure issue
    and pings /fail."""
    run = wf["jobs"]["run"]
    push = next(s for s in run["steps"] if s.get("name") == "Save new versions to the archive")
    assert push["if"].startswith("${{ !cancelled()")
    outcome = next(s for s in wf["jobs"]["report"]["steps"] if s.get("name") == "Outcome")
    assert '"$RUN_RESULT" = failure' in outcome["run"]
    assert '"$PUBLISH_RESULT" = failure' in outcome["run"]


def test_a_daily_run_with_nothing_new_still_counts_as_the_days_run(wf):
    names = step_names(wf["jobs"]["run"])
    assert "Daily run done (nothing new to deploy)" in names
    mark = wf["jobs"]["publish"]["steps"][-1]["run"]
    assert "mark-daily" in mark and "deploy_gate mark" in mark
