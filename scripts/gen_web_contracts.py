"""Write the website's JSON Schemas from the pydantic contract models (D-51).

    uv run python scripts/gen_web_contracts.py           # rewrite contracts/web/*.schema.json
    uv run python scripts/gen_web_contracts.py --check   # exit 1 if any file is out of date

The models in `model/web_contract.py` are the single source; the schema files are what the
website's tests read, so they are committed and must never drift from the models.

It also writes `contracts/web/examples/*.json`: small synthetic payloads (made-up bills, no LIS
text) that both sides' contract tests validate. Python builds them through the models; the
website parses them with its zod schemas. If either side changes alone, a test fails.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from model import web_contract as wc  # noqa: E402
from model.web_contract import SCHEMAS  # noqa: E402

CONTRACTS_DIR = REPO_ROOT / "contracts" / "web"


def render(name: str) -> str:
    """The schema file's exact text: draft 2020-12, keys sorted, so output is byte-stable."""
    schema = SCHEMAS[name].model_json_schema(mode="serialization")
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        **schema,
    }
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def examples() -> dict[str, wc.Contract]:
    """Synthetic payloads covering every branch: an open bill with stage probabilities and
    drivers, a resolved one, one awaiting its official record, null and non-null optional
    fields. Fixed values, so the files are byte-stable."""
    v = wc.SCHEMA_VERSION
    now = dt.datetime(2027, 1, 12, 15, 0, tzinfo=dt.UTC)
    day = dt.date(2027, 1, 12)
    committee = wc.Committee(name="Example Committee", chamber="House")
    open_row = wc.IndexRow(
        bill_number="HB1", title_short="Example short title.", chamber="House",
        patron_name="Example Patron", patron_party="I", stage=1,
        stage_label=wc.STAGE_LABELS[1], p_law=0.71, tier=wc.tier(0.71), status="open",
        is_carryover=False, updated_at=day, p_law_change_24h=0.05,
    )  # fmt: skip
    done_row = wc.IndexRow(
        bill_number="SB2", title_short="Another example.", chamber="Senate", patron_name=None,
        patron_party=None, stage=4, stage_label=wc.STAGE_LABELS[4], p_law=None, tier=None,
        status="enacted", is_carryover=True, updated_at=day, p_law_change_24h=None,
    )  # fmt: skip
    wait_row = wc.IndexRow(
        bill_number="HB3", title_short="A third example.", chamber="House",
        patron_name="Example Patron", patron_party="I", stage=3, stage_label=wc.STAGE_LABELS[3],
        p_law=None, tier=None, status="awaiting_record", is_carryover=False, updated_at=day,
        p_law_change_24h=None,
    )  # fmt: skip
    common = {"schema_version": v, "model_version": "example-v0", "generated_at_utc": now}
    bill_open = wc.BillDetail(
        **open_row.model_dump(), **common, title_full="An example full title.",
        lis_url="https://lis.virginia.gov/bill-details/20271/HB1",
        summaries=wc.Summaries(introduced="Example summary.", latest="Example summary."),
        patrons=[wc.Patron(name="Example Patron", party="I", role="chief_patron")],
        committee=committee, next_hearing=wc.Hearing(date=day, committee=committee),
        committee_record=wc.CommitteeRecord(session_year=2025, n_bills_referred=300,
                                            kill_rate=0.12, no_vote_death_rate=0.01),
        companions=["SB5"],
        events=[wc.BillEvent(date=day, kind="filed", text="Prefiled and ordered printed")],
        forecast_as_of=day,
        stage_probabilities=wc.StageProbabilities(p1=None, p2=0.9, p3=0.85, p4=0.93),
        trajectory=[wc.TrajectoryPoint(date=day, p_law=0.71)],
        drivers=wc.Drivers(
            up=[wc.Driver(group="committee", effect=0.08, text="An example reason, as of Jan 12.")],
            down=[wc.Driver(group="chamber", effect=-0.02, text="Another example reason.")],
            note="Example note.",
        ),
        awaiting=None, outcome=None,
    )  # fmt: skip
    bill_done = wc.BillDetail(
        **done_row.model_dump(), **common, title_full="Another example.",
        lis_url="https://lis.virginia.gov/bill-details/20271/SB2",
        summaries=wc.Summaries(introduced=None, latest=None), patrons=[], committee=None,
        next_hearing=None, committee_record=None, companions=[], events=[],
        forecast_as_of=None, stage_probabilities=None, trajectory=[],
        drivers=None, awaiting=None,
        outcome=wc.Outcome(status="enacted", date=day, reason="governor_approved",
                           chapter_number=1, incorporated_into=None),
    )  # fmt: skip
    bill_wait = wc.BillDetail(
        **wait_row.model_dump(), **common, title_full="A third example.",
        lis_url="https://lis.virginia.gov/bill-details/20271/HB3",
        summaries=wc.Summaries(introduced=None, latest=None), patrons=[], committee=None,
        next_hearing=None, committee_record=None, companions=[], events=[],
        forecast_as_of=None, stage_probabilities=None,
        trajectory=[wc.TrajectoryPoint(date=day, p_law=0.9)], drivers=None,
        awaiting=wc.AwaitingRecord(deadline="governor", deadline_date=day), outcome=None,
    )  # fmt: skip
    return {
        "bill_open": bill_open,
        "bill_resolved": bill_done,
        "bill_awaiting": bill_wait,
        "bills_index": wc.BillIndex(
            schema_version=v,
            generated_at_utc=now,
            model_version="example-v0",
            session_code="20271",
            bills=[open_row, done_row, wait_row],
        ),  # fmt: skip
        "home": wc.Home(
            schema_version=v,
            generated_at_utc=now,
            movers=[
                wc.Mover(
                    bill_number="HB1",
                    title_short="Example short title.",
                    p_law=0.71,
                    change_24h=0.05,
                    latest_action=wc.LatestAction(date=day, text="Example action."),
                )
            ],
            docket_date=day,
            on_docket=[
                wc.DocketItem(
                    bill_number="HB1",
                    title_short="Example short title.",
                    committee=committee,
                    p_law=0.71,
                )
            ],
            new_since=day,
            new_bills=[
                wc.NewBill(
                    bill_number="HB1",
                    title_short="Example short title.",
                    first_seen=day,
                    p_law=None,
                )
            ],
        ),  # fmt: skip
        "meta": wc.Meta(
            schema_version=v,
            generated_at_utc=now,
            model_name="example",
            model_version="example-v0",
            training_sessions=[2016, 2025],
            session_code="20271",
            session_year=2027,
            data_through_date=day,
            calendar=[
                wc.CalendarDate(key="day_1", label="Session opens", date=day, status="official")
            ],
            session_clock=wc.SessionClock(
                today=day,
                session_day=0,
                scheduled_length_days=46,
                days_to_crossover=28,
                days_to_adjournment=46,
            ),
            counts=wc.Counts(
                bills=3, open=1, awaiting_record=1, enacted=1, failed=0, incorporated=0, continued=0
            ),
            preview=wc.Preview(note="Example preview note.", as_of=day),
            site=wc.Site(
                name="Example Site",
                url="https://example.org",
                owner_name="Example Owner",
                contact_email="owner@example.org",
            ),
            attribution="Example attribution.",
            source_url="https://lis.virginia.gov/data-files",
        ),  # fmt: skip
        "status": wc.Status(
            schema_version=v,
            generated_at_utc=now,
            run_started_at_utc=now,
            run_seconds=1.5,
            data_through_date=day,
            stale_after_minutes=60,
            lis_files=[
                wc.LisFile(
                    file="History",
                    http_status=200,
                    last_modified_utc=now,
                    last_checked_utc=now,
                    age_minutes=0,
                ),
                wc.LisFile(
                    file="VoteStatements",
                    http_status=404,
                    last_modified_utc=None,
                    last_checked_utc=now,
                    age_minutes=None,
                ),
            ],
            overdue_records=[
                wc.OverdueRecord(bill_number="HB3", deadline_date=dt.date(2027, 1, 2), days_past=10)
            ],
        ),  # fmt: skip
    }


def outputs() -> dict[Path, str]:
    """Every generated file and its exact text."""
    files = {CONTRACTS_DIR / f"{name}.schema.json": render(name) for name in SCHEMAS}
    for name, model in examples().items():
        files[CONTRACTS_DIR / "examples" / f"{name}.json"] = model.model_dump_json(indent=2) + "\n"
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if a schema file is stale")
    args = parser.parse_args(argv)
    stale = []
    for path, text in sorted(outputs().items()):
        if path.exists() and path.read_text() == text:
            continue
        if args.check:
            stale.append(path.relative_to(REPO_ROOT))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            print(f"wrote {path.relative_to(REPO_ROOT)}")
    if stale:
        print("out of date (run scripts/gen_web_contracts.py):", *stale, sep="\n  ")
        return 1
    print("web contracts up to date")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
