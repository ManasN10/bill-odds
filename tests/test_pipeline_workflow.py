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


def test_only_a_publishing_run_with_scores_reaches_the_audit_and_deploy_jobs(wf):
    cond = wf["jobs"]["audit"]["if"]
    assert "needs.run.outputs.mode == 'publish'" in cond and "scored == 'true'" in cond
    assert wf["jobs"]["deploy"]["needs"] == ["run", "audit"]  # skipped unless audit succeeded
    assert {wf["jobs"][j]["environment"] for j in ("audit", "deploy")} == {"production"}


def test_the_job_that_can_write_and_sign_runs_no_npm_or_vercel_code(wf):
    """A compromised npm dependency must not reach the audit-log token or the signing identity."""
    audit = wf["jobs"]["audit"]
    assert set(audit["permissions"]) == {"contents", "id-token", "attestations"}
    text = yaml.safe_dump(audit)
    assert "npm" not in text and "vercel" not in text.lower() and "setup-node" not in text
    assert wf["jobs"]["deploy"]["permissions"] == {"contents": "read"}
    writers = [
        n for n, j in wf["jobs"].items() if "write" in yaml.safe_dump(j.get("permissions", {}))
    ]
    assert sorted(writers) == ["audit", "report"]  # report: issues only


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


def test_vercel_lives_only_in_the_deploy_job_and_attestation_only_in_audit(wf):
    for name, job in wf["jobs"].items():
        text = yaml.safe_dump(job)
        if name != "deploy":
            assert "VERCEL_TOKEN" not in text and "deploy --prebuilt" not in text
        if name != "audit":
            assert "attest-build-provenance" not in text


def test_the_snapshot_is_pushed_and_attested_before_the_site_changes(wf):
    audit = step_names(wf["jobs"]["audit"])
    first = audit.index("Only the frozen model's forecast may publish")
    push = audit.index("Write and push the snapshot (never forced)")
    attest = next(i for i, n in enumerate(audit) if "attest-build-provenance" in n)
    assert first < push < attest == len(audit) - 1
    step = wf["jobs"]["audit"]["steps"][attest]
    assert "outputs.head" in step["with"]["subject-path"]
    assert "outputs.snapshot" in step["with"]["subject-path"]
    names = step_names(wf["jobs"]["deploy"])
    deploy = names.index("Deploy to production")
    live = names.index("The live site serves this run's files")
    mark = names.index("Record the deploy, its lag and the day's run")
    assert deploy < live < mark


def test_only_the_audit_checkout_keeps_its_token(wf):
    kept = []
    for name, job in wf["jobs"].items():
        for step in job["steps"]:
            checkout = step.get("uses", "").startswith("actions/checkout@")
            if checkout and step.get("with", {}).get("persist-credentials") is not False:
                kept.append((name, step["with"].get("ref")))
    assert kept == [("audit", "audit-log")]


def test_issues_and_the_dead_mans_switch_act_only_for_live_runs(wf):
    report = wf["jobs"]["report"]
    assert report["if"] == "always()"
    issues = next(s for s in report["steps"] if s.get("name", "").startswith("Issues"))
    assert issues["env"]["GITHUB_TOKEN"] == "${{ env.LIVE == 'true' && github.token || '' }}"
    assert "--dry-run" in issues["run"]
    ping = next(s for s in report["steps"] if s.get("name", "").startswith("Dead-man"))
    assert ping["if"] == "env.LIVE == 'true'"
    # live comes from the event and inputs, never from a step that may not have run
    live = wf["env"]["LIVE"]
    assert "inputs.publish" in live and "vars.PIPELINE_LIVE == 'true'" in live
    assert "steps." not in live and "needs." not in live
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
    assert _outcome(wf, "failure", "skipped", "skipped")["failed"] == "true"
    assert wf["jobs"]["report"]["needs"] == ["run", "audit", "deploy"]


def _outcome(wf, run, audit, deploy, gate="true", tmp=None) -> dict:
    """Run the report job's Outcome script under bash with these job results."""
    import os
    import subprocess
    import tempfile

    step = next(s for s in wf["jobs"]["report"]["steps"] if s.get("name") == "Outcome")
    with tempfile.NamedTemporaryFile("r", suffix=".out") as out:
        env = {**os.environ, "RUN_RESULT": run, "AUDIT_RESULT": audit, "DEPLOY_RESULT": deploy,
               "GATE_RUN": gate, "GITHUB_OUTPUT": out.name}  # fmt: skip
        subprocess.run(["bash", "-e", "-c", step["run"]], env=env, check=True)
        return dict(line.split("=", 1) for line in out.read().splitlines())


@pytest.mark.parametrize(
    ("run", "audit", "deploy", "failed"),
    [
        ("success", "success", "success", "false"),
        ("success", "skipped", "skipped", "false"),  # a rehearsal, or nothing new to deploy
        ("failure", "skipped", "skipped", "true"),
        ("cancelled", "skipped", "skipped", "true"),  # timeout-minutes, a lost runner
        ("success", "cancelled", "skipped", "true"),  # the audit job timed out after its push
        ("success", "success", "failure", "true"),
        ("success", "success", "cancelled", "true"),
    ],
)
def test_a_cancelled_or_timed_out_job_counts_as_a_failure(wf, run, audit, deploy, failed):
    """Counting only "failure" closed the open issue and pinged success after a run that
    timed out and published nothing (the launch audit, D-67)."""
    assert _outcome(wf, run, audit, deploy)["failed"] == failed


def test_a_skipped_tick_neither_opens_nor_clears_the_failure_issue(wf):
    """Between the daily runs on a day without session, the hourly ticks do nothing; one of
    them used to close the issue a failed daily run had opened."""
    assert _outcome(wf, "success", "skipped", "skipped", gate="false") == {
        "detail": "run: success; audit: skipped; deploy: skipped",
        "failed": "false",
        "idle": "true",
    }
    assert _outcome(wf, "success", "skipped", "skipped", gate="true")["idle"] == "false"
    issues = next(
        s for s in wf["jobs"]["report"]["steps"] if s.get("name", "").startswith("Issues")
    )
    assert 'if [ "$IDLE" != true ]; then' in issues["run"]
    assert issues["env"]["IDLE"] == "${{ steps.outcome.outputs.idle }}"


def test_a_daily_run_with_nothing_new_still_counts_as_the_days_run(wf):
    names = step_names(wf["jobs"]["run"])
    assert "Daily run done (nothing new to deploy)" in names
    mark = wf["jobs"]["deploy"]["steps"][-1]["run"]
    assert "mark-daily" in mark and "deploy_gate mark" in mark


def test_the_movers_draft_can_never_fail_a_run_and_leaves_only_with_a_publish(wf):
    """D-66: the movers step is best-effort, and its drafts (which quote forecasts) are kept as
    an artifact only by a publishing run, never by a rehearsal."""
    steps = {s.get("name"): s for s in wf["jobs"]["run"]["steps"]}
    draft = steps["Movers draft (never fails the run)"]
    assert draft["continue-on-error"] is True and draft["timeout-minutes"] <= 10
    assert "|| echo" in draft["run"] and "secrets." not in yaml.safe_dump(draft)
    keep = steps["Keep the movers draft"]
    assert keep["continue-on-error"] is True
    assert "steps.mode.outputs.mode == 'publish'" in keep["if"]
    names = step_names(wf["jobs"]["run"])
    assert names.index("Audit-log snapshot (local; never pushed from this job)") < names.index(
        "Movers draft (never fails the run)"
    )


def test_what_leaves_the_run_job_is_fingerprinted_and_uploaded_before_any_npm_code(wf):
    """npm ci runs third-party install scripts. The run artifact (the forecasts the audit job
    signs) and the findings are uploaded before it, and the audit job checks the digest
    (the launch audit, D-67)."""
    steps = wf["jobs"]["run"]["steps"]
    node = next(i for i, s in enumerate(steps) if "setup-node" in s.get("uses", ""))
    uploads = [i for i, s in enumerate(steps) if "upload-artifact" in s.get("uses", "")]
    assert uploads and max(uploads) < node
    digest = next(i for i, s in enumerate(steps) if s.get("id") == "run_digest")
    keep = next(
        i for i, s in enumerate(steps) if s.get("name") == "Keep the run for the publish job"
    )
    assert digest < keep
    assert wf["jobs"]["run"]["outputs"]["run_digest"] == "${{ steps.run_digest.outputs.digest }}"


def test_the_audit_job_refuses_a_run_artifact_changed_after_its_digest(wf, tmp_path):
    import os
    import subprocess

    make = next(s for s in wf["jobs"]["run"]["steps"] if s.get("id") == "run_digest")["run"]
    audit = wf["jobs"]["audit"]["steps"]
    check = next(s for s in audit if s.get("name", "").startswith("The run is the one"))
    guard = next(i for i, s in enumerate(audit) if s.get("name", "").startswith("Only the frozen"))
    assert audit.index(check) < guard  # checked before anything reads the run
    (tmp_path / "run" / "web").mkdir(parents=True)
    (tmp_path / "run" / "scores.json").write_text('{"p_law": 0.42}')
    (tmp_path / "run" / "web" / "index.json").write_text("{}")
    out = tmp_path / "out"
    env = {**os.environ, "GITHUB_OUTPUT": str(out)}
    subprocess.run(["bash", "-e", "-c", make], cwd=tmp_path, env=env, check=True)
    digest = out.read_text().split("=", 1)[1].strip()

    def checked() -> int:
        e = {**os.environ, "EXPECTED": digest}
        return subprocess.run(["bash", "-e", "-c", check["run"]], cwd=tmp_path, env=e).returncode

    assert checked() == 0
    (tmp_path / "run" / "scores.json").write_text('{"p_law": 0.99}')  # rewritten after the digest
    assert checked() != 0
