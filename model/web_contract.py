"""The data contract between the Python pipeline and the website (D-51).

The site reads four kinds of JSON from `web/public/data/`:

- `meta.json` (`Meta`): model version, session, calendar, counts, attribution.
- `status.json` (`Status`): freshness, the run time and the age of each LIS file.
- `bills/index.json` (`BillIndex`): one short row per bill, for the home page.
- `bills/{bill_number}.json` (`BillDetail`): everything one bill page shows.

**One source of truth.** These pydantic models are the contract. `scripts/gen_web_contracts.py`
writes their JSON Schemas to `contracts/web/*.schema.json` (`--check` fails if a file is out of
date). The writer validates every payload twice: through the model, and against the committed
schema file. The website's zod schemas (`web/src/lib/contract.ts`) are tested against the same
schema files, so a field renamed on one side fails a test on the other.

**Conventions.** Every key is always present (no defaults); a value the pipeline does not have
yet is `null`, never a missing key. Extra keys are rejected. Dates are Eastern calendar dates
(`YYYY-MM-DD`, as LIS records them); timestamps are UTC with a `Z`.
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = 1

BillNumber = Annotated[str, Field(pattern=r"^(HB|SB)[1-9][0-9]*$")]
# A forecast probability for an open bill: strictly between 0 and 1 (never certain).
Probability = Annotated[float, Field(gt=0, lt=1)]
Party = Literal["D", "R", "I"]
BillStatus = Literal["open", "enacted", "failed", "incorporated", "continued"]
Tier = Literal["likely", "toss_up", "long_shot"]
Chamber = Literal["House", "Senate"]

# Stage = the highest milestone the bill has reached (the model's current_stage feature, plus 4
# for an enacted bill). Labels are neutral and describe the step, not a judgment.
STAGE_LABELS = {
    0: "Introduced",
    1: "Reported from committee",
    2: "Passed one chamber",
    3: "Passed both chambers",
    4: "Signed into law",
}


def percent(p: float) -> int:
    """The whole percentage the site shows: half-up rounding, clamped to 1-99 for open bills.

    Half-up (not Python's round-half-to-even) so it matches JavaScript's Math.round on the site.
    0.4% shows as "<1%" and 99.6% as ">99%"; the clamp keeps the tier consistent with that.
    """
    return min(99, max(1, math.floor(p * 100 + 0.5)))


def tier(p: float) -> Tier:
    """Likely >= 70%, Toss-up 30-69%, Long shot < 30%, on the percentage the reader sees."""
    pct = percent(p)
    return "likely" if pct >= 70 else "toss_up" if pct >= 30 else "long_shot"


class Contract(BaseModel):
    """Base for every payload model: unknown keys are an error, and models are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------- bills/index.json
class IndexRow(Contract):
    bill_number: BillNumber
    title_short: str = Field(description="LIS catchline (current short title).")
    chamber: Chamber = Field(description="Chamber of origin.")
    patron_name: str | None = Field(description="Chief patron's full name.")
    patron_party: Party | None = Field(description="Chief patron's party (LegiScan, D-25).")
    stage: int = Field(ge=0, le=4, description="Highest milestone reached; see stage_label.")
    stage_label: str
    p_law: Probability | None = Field(description="P(becomes law); null once resolved.")
    tier: Tier | None = Field(description="Tier of p_law; null once resolved.")
    status: BillStatus
    is_carryover: bool = Field(description="Continued from the 2026 session.")
    updated_at: dt.date = Field(description="Date of the bill's latest recorded action.")


class BillIndex(Contract):
    schema_version: Literal[1]
    generated_at_utc: dt.datetime
    model_version: str
    session_code: str
    bills: list[IndexRow]


# ---------------------------------------------------------------- bills/{bill_number}.json
class Summaries(Contract):
    introduced: str | None = Field(description="Official LIS summary as introduced.")
    latest: str | None = Field(description="Most recent official summary (may equal introduced).")


class Patron(Contract):
    name: str
    party: Party | None
    role: Literal["chief_patron", "chief_co_patron", "co_patron"]


class Committee(Contract):
    name: str
    chamber: Chamber


class Hearing(Contract):
    date: dt.date
    committee: Committee


class TrajectoryPoint(Contract):
    date: dt.date
    p_law: Probability


class Outcome(Contract):
    status: Literal["enacted", "failed", "incorporated", "continued"]
    date: dt.date = Field(
        description="Resolution date: the action or the deadline that settled it."
    )
    reason: str = Field(description="How it was settled, e.g. passed_by_indefinitely.")
    chapter_number: int | None = Field(description="Acts of Assembly chapter, if enacted.")
    incorporated_into: str | None = Field(description="Surviving bill, if incorporated.")


class BillDetail(IndexRow):
    schema_version: Literal[1]
    model_version: str
    generated_at_utc: dt.datetime
    title_full: str = Field(description="Title as introduced.")
    lis_url: str
    summaries: Summaries
    patrons: list[Patron]
    committee: Committee | None = Field(description="Committee holding the bill now, if any.")
    next_hearing: Hearing | None
    stage_probabilities: None = Field(description="Reserved: P(clear each stage); later phase.")
    trajectory: list[TrajectoryPoint] = Field(description="Daily p_law on the bill's open days.")
    drivers: list[str] = Field(max_length=0, description="Reserved: forecast explanations.")
    outcome: Outcome | None = Field(description="Null while open.")


# ---------------------------------------------------------------- meta.json
class CalendarDate(Contract):
    key: str = Field(description="e.g. crossover, adjournment_sine_die.")
    label: str
    date: dt.date
    status: Literal["official", "estimated", "verify"]


class Counts(Contract):
    bills: int = Field(ge=0)
    open: int = Field(ge=0)
    enacted: int = Field(ge=0)
    failed: int = Field(ge=0)
    incorporated: int = Field(ge=0)
    continued: int = Field(ge=0)


class Site(Contract):
    """Public identity from config/site.yaml (D-16), so the website never hardcodes it."""

    name: str
    owner_name: str
    contact_email: str


class Meta(Contract):
    schema_version: Literal[1]
    generated_at_utc: dt.datetime
    model_name: str
    model_version: str
    training_sessions: list[int] = Field(description="Session years the model learned from.")
    session_code: str
    session_year: int
    data_through_date: dt.date = Field(description="Last day the event history covers (D-50).")
    calendar: list[CalendarDate]
    counts: Counts
    site: Site
    attribution: str
    source_url: str


# ---------------------------------------------------------------- status.json
class LisFile(Contract):
    file: str = Field(description="LIS file name without .csv, e.g. History.")
    http_status: int = Field(description="Status of the latest fetch (200, 304, or 404).")
    last_modified_utc: dt.datetime | None = Field(description="Server's Last-Modified header.")
    last_checked_utc: dt.datetime = Field(description="When the pipeline last fetched it.")
    age_minutes: int | None = Field(description="generated_at_utc minus last_modified_utc.")


class Status(Contract):
    schema_version: Literal[1]
    generated_at_utc: dt.datetime
    run_started_at_utc: dt.datetime
    run_seconds: float = Field(ge=0)
    data_through_date: dt.date
    stale_after_minutes: int = Field(gt=0, description="The site warns past this age.")
    lis_files: list[LisFile]


# File name -> model, for the schema generator and the contract tests.
SCHEMAS: dict[str, type[Contract]] = {
    "meta": Meta,
    "status": Status,
    "bills_index": BillIndex,
    "bill": BillDetail,
}
