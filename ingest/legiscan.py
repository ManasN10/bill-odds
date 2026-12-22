"""LegiScan datasets: Virginia sessions 2016-2024 and the live 2027 people records (Phase 1, D-28).

LegiScan publishes one ZIP "dataset" per legislative session, holding one JSON file per bill,
per person and per roll call. Two API calls are all we need:

* `getDatasetList&state=VA` lists every Virginia session with its `session_id`, a
  `dataset_hash` that changes whenever the dataset is rebuilt, and an `access_key`;
* `getDataset&id=<session_id>&access_key=<...>` returns the ZIP, base64-encoded inside JSON.

Query budget (D-28): one list call plus one download per session, about 12 for the whole
backfill, against a free tier of 10,000 a month. A dataset whose `dataset_hash` equals the one in
our last manifest line is not downloaded again, so reruns cost only the list call. Every query is
logged with a running monthly count in `data/raw/legiscan/_queries.jsonl`.

The API key comes from `LEGISCAN_API_KEY` and sits in the query string, so every URL passes
through `fetch.redact` before it is written anywhere: logs, the manifest, exceptions.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import os
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from ingest import settings
from ingest.fetch import (
    FetchError,
    PoliteClient,
    append_manifest,
    read_manifest,
    redact,
    utc_now,
    write_once,
)
from ingest.sources import LEGISCAN_API, LEGISCAN_STATE, match_legiscan_sessions

log = logging.getLogger(__name__)


class MissingKeyError(RuntimeError):
    pass


def api_key() -> str:
    key = os.environ.get("LEGISCAN_API_KEY", "").strip()
    if not key:
        raise MissingKeyError(
            "LEGISCAN_API_KEY is not set. Export it in the shell that runs ingestion "
            "(never commit it); see D-28."
        )
    return key


def api_url(op: str, **params: Any) -> str:
    """Build a LegiScan API URL. The result contains the key: redact it before logging."""
    return LEGISCAN_API + "?" + urlencode({"key": api_key(), "op": op, **params})


def legiscan_dir() -> Path:
    return settings.raw_dir() / "legiscan"


def _log_query(op: str, url: str, status: int | str, at: datetime) -> int:
    """Append one line per API query; return this calendar month's count so far."""
    path = legiscan_dir() / "_queries.jsonl"
    month = at.strftime("%Y-%m")
    count = 1
    if path.exists():
        with path.open(encoding="utf-8") as fh:
            count += sum(1 for line in fh if json.loads(line).get("month") == month)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = {
        "at_utc": at.isoformat().replace("+00:00", "Z"),
        "month": month,
        "op": op,
        "url": redact(url),
        "status": status,
        "month_count": count,
    }
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, sort_keys=True) + "\n")
    log.info("legiscan_query op=%s status=%s month=%s month_count=%d", op, status, month, count)
    return count


def _call(client: PoliteClient, op: str, **params: Any) -> dict[str, Any]:
    url = api_url(op, **params)
    at = utc_now()
    try:
        resp = client.get(url)
    except FetchError as exc:
        _log_query(op, url, "error", at)
        raise FetchError(redact(str(exc))) from None
    _log_query(op, url, resp.status_code, at)
    if resp.status_code != 200:
        raise FetchError(f"LegiScan {op}: HTTP {resp.status_code}")
    try:
        payload = resp.json()
    except ValueError:
        raise FetchError(f"LegiScan {op}: response is not JSON") from None
    if payload.get("status") != "OK":
        # LegiScan reports errors as {"status": "ERROR", "alert": {"message": ...}}.
        msg = redact(json.dumps(payload.get("alert", payload))[:300])
        raise FetchError(f"LegiScan {op}: status {payload.get('status')!r}: {msg}")
    return payload


def get_dataset_list(client: PoliteClient) -> list[dict[str, Any]]:
    """Fetch Virginia's dataset list and archive the response (without the key, which it lacks)."""
    payload = _call(client, "getDatasetList", state=LEGISCAN_STATE)
    datasets = payload.get("datasetlist")
    if not isinstance(datasets, list) or not datasets:
        raise FetchError("LegiScan getDatasetList: no 'datasetlist' in the response")
    raw = json.dumps(payload, sort_keys=True, indent=1).encode()
    sha = hashlib.sha256(raw).hexdigest()
    stamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
    write_once(legiscan_dir() / "_dataset_list" / f"{stamp}__{sha[:12]}.json", raw)
    return datasets


def _last_dataset_entry(session_code: str) -> dict | None:
    best = None
    for e in read_manifest():
        if (
            e.get("source_era") == "legiscan"
            and e.get("session_code") == session_code
            and e.get("changed")
        ):
            best = e
    return best


@dataclass
class DatasetResult:
    session_code: str
    downloaded: bool
    changed: bool
    archive_path: Path | None
    dataset_hash: str


def fetch_dataset(
    client: PoliteClient, session_code: str, listing: dict[str, Any], *, force: bool = False
) -> DatasetResult:
    """Download one session's dataset unless its `dataset_hash` matches our last copy."""
    dataset_hash = str(listing["dataset_hash"])
    prev = _last_dataset_entry(session_code)
    fetched_at = utc_now()
    base = {
        "url": LEGISCAN_API + f"?op=getDataset&id={listing['session_id']}",
        "source_era": "legiscan",
        "session_code": session_code,
        "file": "dataset",
        "fetched_at_utc": fetched_at.isoformat().replace("+00:00", "Z"),
        "etag": None,
        "last_modified": listing.get("dataset_date"),
        "encoding": None,
        "dataset_hash": dataset_hash,
        "legiscan_session_id": listing["session_id"],
        "legiscan_session_name": listing.get("session_name"),
    }
    if prev and prev.get("dataset_hash") == dataset_hash and not force:
        # The listing says nothing changed: no download, no query spent.
        append_manifest(
            {
                **base,
                "status": 304,
                "sha256": prev["sha256"],
                "bytes": prev["bytes"],
                "changed": False,
                "archive_path": prev["archive_path"],
            }
        )
        log.info("unchanged session_code=%s source=legiscan reason=dataset_hash", session_code)
        return DatasetResult(session_code, False, False, None, dataset_hash)

    payload = _call(
        client, "getDataset", id=listing["session_id"], access_key=listing["access_key"]
    )
    try:
        zbytes = base64.b64decode(payload["dataset"]["zip"], validate=True)
        zipfile.ZipFile(io.BytesIO(zbytes)).testzip()
    except (KeyError, ValueError, zipfile.BadZipFile) as exc:
        raise FetchError(
            f"LegiScan dataset {session_code}: bad ZIP ({type(exc).__name__})"
        ) from None
    sha = hashlib.sha256(zbytes).hexdigest()
    entry = {**base, "status": 200, "sha256": sha, "bytes": len(zbytes)}
    if prev and prev.get("sha256") == sha:
        append_manifest({**entry, "changed": False, "archive_path": prev["archive_path"]})
        return DatasetResult(session_code, True, False, None, dataset_hash)
    stamp = fetched_at.strftime("%Y%m%dT%H%M%SZ")
    path = legiscan_dir() / session_code / f"{stamp}__{sha[:12]}.zip"
    write_once(path, zbytes)
    rel = path.relative_to(settings.raw_dir()).as_posix()
    append_manifest({**entry, "changed": True, "archive_path": rel})
    log.info("archived session_code=%s source=legiscan bytes=%d", session_code, len(zbytes))
    return DatasetResult(session_code, True, True, path, dataset_hash)


def fetch_sessions(
    client: PoliteClient, session_codes: list[str], *, force: bool = False
) -> list[DatasetResult]:
    """List datasets once, map our session codes onto them (failing on any gap), download each."""
    from ingest.sources import LEGISCAN_SESSIONS

    wanted = [s for s in LEGISCAN_SESSIONS if s.session_code in session_codes]
    unknown = set(session_codes) - {s.session_code for s in wanted}
    if unknown:
        raise KeyError(f"not LegiScan sessions in scope: {sorted(unknown)}")
    listing = get_dataset_list(client)
    mapping = match_legiscan_sessions(listing, wanted)
    return [fetch_dataset(client, code, mapping[code], force=force) for code in session_codes]


def read_dataset(path: Path) -> dict[str, list[dict[str, Any]]]:
    """Open an archived dataset ZIP: {"bill": [...], "people": [...], "vote": [...]}.

    Each JSON file wraps one object under a single top-level key (`bill`, `person` or
    `roll_call`); this returns the inner objects, grouped by the ZIP folder they came from.
    Files are read in sorted name order so every run sees the same order.
    """
    wrapper = {"bill": "bill", "people": "person", "vote": "roll_call"}
    out: dict[str, list[dict[str, Any]]] = {k: [] for k in wrapper}
    with zipfile.ZipFile(path) as zf:
        for name in sorted(zf.namelist()):
            if not name.endswith(".json"):
                continue
            kind = Path(name).parent.name
            if kind not in out:
                continue
            obj = json.loads(zf.read(name))
            if set(obj) != {wrapper[kind]}:
                raise ValueError(
                    f"{name}: expected one top-level key {wrapper[kind]!r}, got {sorted(obj)}"
                )
            out[kind].append(obj[wrapper[kind]])
    return out
