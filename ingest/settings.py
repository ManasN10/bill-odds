"""Paths and values every ingestion module shares, read from config/ and the environment.

Nothing here is a secret: the LegiScan key is read from the environment where it is used
(`ingest.legiscan`), never stored in a module-level constant that a traceback could print.
"""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = REPO_ROOT / "config"
CONTRACTS_DIR = Path(__file__).resolve().parent / "contracts"

# Bump when the client's behaviour changes, so LIS can tell our versions apart in its logs.
CLIENT_VERSION = "1.0"


def data_root() -> Path:
    """Root of the local data tree.

    `BILLODDS_DATA_DIR` lets tests and CI point the whole pipeline at a temporary folder, so a
    test can never write into the real archive.
    """
    return Path(os.environ.get("BILLODDS_DATA_DIR") or REPO_ROOT / "data")


def raw_dir() -> Path:
    return data_root() / "raw"


def manifest_path() -> Path:
    return raw_dir() / "_manifest.jsonl"


def validated_dir() -> Path:
    return raw_dir() / "validated"


def bronze_dir() -> Path:
    return data_root() / "warehouse" / "bronze"


@cache
def load_yaml(name: str) -> dict[str, Any]:
    """Load `config/<name>.yaml` once per process."""
    with open(CONFIG_DIR / f"{name}.yaml", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def user_agent() -> str:
    """The crawler User-Agent, built from config/site.yaml (D-16, D-26).

    The LIS terms ask crawlers to identify themselves, so the string carries the site URL and a
    contact address. Both come from config so a new contact never needs a code change.
    """
    site = load_yaml("site")
    return site["crawler"]["user_agent"].format(
        version=CLIENT_VERSION,
        url=site["site"]["url"],
        contact_email=site["site"]["contact_email"],
    )
