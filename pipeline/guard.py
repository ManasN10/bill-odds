"""What may be published, checked at every step that could publish (D-60).

    python -m pipeline.guard mode --event E [--publish-input true|false] [--live-var true|false]
    python -m pipeline.guard check --run-dir RUN --tree RUN/web/data

**Mode.** A run is a *rehearsal* unless all three hold: someone asked to publish (a manual run
with the `publish` input set, or a scheduled run while the repository variable `PIPELINE_LIVE`
is `true`), `config/site.yaml` names a frozen model version, and that frozen folder verifies
(hashes, package versions, reference scores; model/frozen.py). A request to publish without a
verified frozen model fails the run: it is never quietly turned into a rehearsal, because then a
schedule that should be live would look fine while publishing nothing. A manual run without
the input is a rehearsal, so the default can never publish.

**Check.** Before the audit-log push and again before the deploy, the run's record and its web
tree must both say: the configured frozen version (vMAJOR.MINOR.PATCH, never `candidate-...`,
`baseline2`, `rehearsal-...` or `synthetic`), no preview, no `--as-of` override, publishable,
and the frozen manifest the run scored with is the committed one. So a preview, candidate or
baseline forecast cannot publish through this path, whatever the workflow inputs say.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

import yaml

from model import frozen

REPO_ROOT = Path(__file__).resolve().parents[1]
SITE_YAML = REPO_ROOT / "config" / "site.yaml"
log = logging.getLogger("pipeline.guard")


class Refused(RuntimeError):
    """This run or tree may not be published."""


def configured_version(path: Path = SITE_YAML) -> str | None:
    return yaml.safe_load(path.read_text())["publish"].get("model_version")


def requested(event: str, publish_input: str, live_var: str) -> bool:
    if event == "workflow_dispatch":
        return publish_input == "true"
    if event == "schedule":
        return live_var == "true"
    return False


def decide_mode(event: str, publish_input: str, live_var: str, *, version: str | None,
                verify=frozen.verify_parity, root: Path = frozen.FROZEN_ROOT) -> str:  # fmt: skip
    if not requested(event, publish_input, live_var):
        return "rehearsal"
    if not version:
        raise Refused("publishing was requested but config/site.yaml names no frozen model "
                      "(publish.model_version): freeze first (D-60)")  # fmt: skip
    try:
        verify(frozen.folder(version, root))
    except frozen.FrozenError as exc:
        raise Refused(
            f"publishing was requested but the frozen model does not verify: {exc}"
        ) from None
    return "publish"


def check(run: dict, tree: Path, *, version: str | None, root: Path = frozen.FROZEN_ROOT):
    """Raise Refused unless the run and its tree are a publishable frozen-model forecast."""
    if not version or not frozen.VERSION_RE.match(version):
        raise Refused(f"no frozen model version configured ({version!r})")
    m = run.get("manifest", {})
    problems = []
    if run.get("mode") != "publish":
        problems.append(f"the run is a {run.get('mode')!r}, not a publish")
    if m.get("model_version") != version:
        problems.append(f"the run's model is {m.get('model_version')!r}, not {version}")
    if not m.get("publishable"):
        problems.append("the run is not publishable")
    rule = m.get("as_of_rule", {})
    if rule.get("override") or rule.get("source") not in ("history", "bills"):
        problems.append(f"the as-of day is not by the rule ({rule.get('source')!r})")
    committed = root / version / "manifest.json"
    if not committed.exists() or m.get("frozen_manifest_sha256") != frozen.sha256(committed):
        problems.append("the run did not score with the committed frozen model")
    meta = json.loads((tree / "meta.json").read_text()) if (tree / "meta.json").exists() else {}
    index_path = tree / "bills" / "index.json"
    index = json.loads(index_path.read_text()) if index_path.exists() else {}
    if meta.get("preview") is not None:
        problems.append("the web tree is a preview")
    if meta.get("model_version") != version or index.get("model_version") != version:
        problems.append(f"the web tree's model is {meta.get('model_version')!r} / "
                        f"{index.get('model_version')!r}, not {version}")  # fmt: skip
    if problems:
        raise Refused("; ".join(problems))


def _out(values: dict[str, str]) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.writelines(f"{k}={v}\n" for k, v in values.items())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline.guard", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("mode")
    m.add_argument("--event", required=True)
    m.add_argument("--publish-input", default="false")
    m.add_argument("--live-var", default="false")
    c = sub.add_parser("check")
    c.add_argument("--run-dir", type=Path, required=True)
    c.add_argument("--tree", type=Path, required=True)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s %(message)s")
    version = configured_version()
    try:
        if args.cmd == "mode":
            mode = decide_mode(args.event, args.publish_input, args.live_var, version=version)
            log.info("event=mode mode=%s model_version=%s", mode, version)
            _out({"mode": mode, "model_version": version or ""})
        else:
            run = json.loads((args.run_dir / "scores.json").read_text())
            check(run, args.tree, version=version)
            log.info("event=publishable model_version=%s", version)
    except Refused as exc:
        log.error("event=refused reason=%s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
