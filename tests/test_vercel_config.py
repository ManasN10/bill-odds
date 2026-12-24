"""Deploys come only from the pipeline (D-52, D-60): no branch push may deploy the site, and the
data files are cached briefly so a new run's numbers reach readers within about a minute."""

from __future__ import annotations

import json
from pathlib import Path

VERCEL = Path(__file__).resolve().parents[1] / "web" / "vercel.json"


def test_no_git_push_on_any_branch_triggers_a_vercel_deployment():
    config = json.loads(VERCEL.read_text())
    # `false` for every branch; a per-branch map would let any branch not named in it deploy
    assert config["git"]["deploymentEnabled"] is False


def test_data_files_are_cached_for_a_minute_at_most():
    config = json.loads(VERCEL.read_text())
    rules = {r["source"]: r["headers"] for r in config["headers"]}
    cache = {h["key"]: h["value"] for h in rules["/data/(.*)"]}["Cache-Control"]
    assert "max-age=60" in cache and "s-maxage=60" in cache and "must-revalidate" in cache
