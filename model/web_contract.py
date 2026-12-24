"""The data contract between the Python pipeline and the website (D-51).

The site reads four kinds of JSON from `web/public/data/`:

- `meta.json` (`Meta`): model version, session, calendar, counts, attribution.
- `status.json` (`Status`): freshness, the run time and the age of each LIS file.
- `bills/index.json` (`BillIndex`): one short row per bill, for the home page.
- `bills/{bill_number}.json` (`BillDetail`): everything one bill page shows.
- `home.json` (`Home`): the home page's three lists (24-hour movers, today's dockets, new bills).

**Version 2 (Phase 4, 2026-12-23).** Adds the `awaiting_record` status (D-56: past a deadline,
not yet recorded by LIS, so no probability), the stage probabilities and dated drivers of the
staged model, the 24-hour change, the session clock and the preview flag, and `home.json`. The
baseline writes null for what it does not have; nothing it published changes meaning.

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

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = 2
Version = Literal[2]

BillNumber = Annotated[str, Field(pattern=r"^(HB|SB)[1-9][0-9]*$")]
# A forecast probability for an open bill: strictly between 0 and 1 (never certain).
Probability = Annotated[float, Field(gt=0, lt=1)]
Party = Literal["D", "R", "I"]
# awaiting_record: a deadline has passed but LIS has not recorded what happened (D-56, owner
# 2026-12-23). No probability is shown, and the bill is never called failed: an enrolled bill
# the governor does not act on becomes law without a signature.
BillStatus = Literal["open", "awaiting_record", "enacted", "failed", "incorporated", "continued"]
# A change of a probability, in probability units (0.059 = 5.9 points); may be negative.
Change = Annotated[float, Field(gt=-1, lt=1)]
Tier = Literal["likely", "toss_up", "long_shot"]
Chamber = Literal["House", "Senate"]

# Stage = the highest milestone the bill has reached (the model's current_stage feature, plus 4
# for an enacted bill). Labels are neutral and describe the step, not a judgment.
STAGE_LABELS = {
    0: "Introduced",
    1: "Reported from committee",
    2: "Passed one chamber",
    3: "Passed both chambers",
    4: "Became law",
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
    p_law_change_24h: Change | None = Field(
        description="p_law minus the forecast of the previous day; null when either is missing "
        "(a new or resolved bill, or no forecast the day before: never a two-day change)."
    )


class BillIndex(Contract):
    schema_version: Version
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


class BillEvent(Contract):
    """A recorded action worth marking on the odds-over-time chart: filing, referrals,
    subcommittee recommendations, milestones, governor actions and the end of the road."""

    date: dt.date
    kind: Literal["filed", "referred", "subcommittee", "committee", "floor", "enrolled",
                  "governor", "law", "ended"]  # fmt: skip
    text: str = Field(description="The LIS action text, as recorded.")


class CommitteeRecord(Contract):
    """The current committee's record in the last session of the same length, from
    mart_committee_bi (computed once there; the site only formats it)."""

    session_year: int
    n_bills_referred: int = Field(ge=0)
    kill_rate: float = Field(ge=0, le=1)
    no_vote_death_rate: float = Field(ge=0, le=1)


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


class StageProbabilities(Contract):
    """The staged model's conditional probabilities (D-55). p1 = P(reported from its first
    committee); p2 = P(passes its chamber of origin | reported); p3 = P(passes both chambers |
    passed one); p4 = P(becomes law | passed both). A stage the bill has already cleared is null.
    p_law is their product (each clipped to [0.005, 0.995] first)."""

    p1: Probability | None
    p2: Probability | None
    p3: Probability | None
    p4: Probability | None


class Driver(Contract):
    group: str = Field(description="Factor group in model/explanations.yaml, e.g. committee.")
    effect: Change = Field(description="p_law minus p_law with this group's push removed.")
    text: str = Field(description="Plain-English sentence; dated where it depends on the day.")


class Drivers(Contract):
    up: list[Driver] = Field(max_length=3, description="Largest pushes up, biggest first.")
    down: list[Driver] = Field(max_length=3, description="Largest pushes down, biggest first.")
    note: str = Field(description="The effects are approximate and do not add up.")


class AwaitingRecord(Contract):
    deadline: Literal["crossover", "committee", "adjournment", "enrollment", "governor"] = Field(
        description="The deadline that passed: crossover, a committee deadline, adjournment, the "
        "enrollment cut-off (D-57) or the governor's action deadline."
    )
    deadline_date: dt.date


class BillDetail(IndexRow):
    schema_version: Version
    model_version: str
    generated_at_utc: dt.datetime
    title_full: str = Field(description="Title as introduced.")
    lis_url: str
    summaries: Summaries
    patrons: list[Patron]
    committee: Committee | None = Field(description="Committee holding the bill now, if any.")
    next_hearing: Hearing | None
    committee_record: CommitteeRecord | None = Field(
        description="Null without a current committee, or one with no comparable session."
    )
    companions: list[BillNumber] = Field(
        description="Identical or companion bills of this session (dim_bill.companion_group_id)."
    )
    events: list[BillEvent] = Field(
        max_length=60, description="Chart markers, oldest first, dated on or before the forecast."
    )
    forecast_as_of: dt.date | None = Field(
        description="The day the forecast's features are true for (before day 1, a bill's "
        "latest weekly forecast day); null without a forecast."
    )
    stage_probabilities: StageProbabilities | None = Field(
        description="Null without a forecast, and for a model with no stages (the baseline)."
    )
    trajectory: list[TrajectoryPoint] = Field(description="Daily p_law on the bill's open days.")
    drivers: Drivers | None = Field(description="Null without a forecast or an explanation.")
    awaiting: AwaitingRecord | None = Field(
        description="Set exactly when status is awaiting_record."
    )
    outcome: Outcome | None = Field(description="Null while open or awaiting a record.")

    @model_validator(mode="after")
    def _one_state(self) -> BillDetail:
        """Exactly one of: a forecast (open), a deadline awaiting its record, an outcome. The
        JSON Schema cannot say this, so the writer checks it before any file is written."""
        has = {"open": self.p_law is not None, "awaiting_record": self.awaiting is not None}
        resolved = self.outcome is not None
        if self.status == "open":
            ok = has["open"] and not has["awaiting_record"] and not resolved
        elif self.status == "awaiting_record":
            ok = has["awaiting_record"] and self.p_law is None and not resolved
        else:
            ok = resolved and self.p_law is None and not has["awaiting_record"]
            ok = ok and self.outcome.status == self.status
        if not ok:
            raise ValueError(f"{self.bill_number}: status {self.status} does not match its fields")
        if self.p_law is None and (self.stage_probabilities or self.drivers):
            raise ValueError(f"{self.bill_number}: stage probabilities or drivers without p_law")
        return self


# ---------------------------------------------------------------- meta.json
class CalendarDate(Contract):
    key: str = Field(description="e.g. crossover, adjournment_sine_die.")
    label: str
    date: dt.date
    status: Literal["official", "estimated", "verify"]


class Counts(Contract):
    bills: int = Field(ge=0)
    open: int = Field(ge=0)
    awaiting_record: int = Field(ge=0)
    enacted: int = Field(ge=0)
    failed: int = Field(ge=0)
    incorporated: int = Field(ge=0)
    continued: int = Field(ge=0)


class Site(Contract):
    """Public identity from config/site.yaml (D-16), so the website never hardcodes it."""

    name: str
    url: str = Field(description="The site's public address, for links, the sitemap and previews.")
    owner_name: str
    contact_email: str


class SessionClock(Contract):
    """Where the session stands on `today`, the Eastern date the files were generated. Computed
    once here (one definition per number); the site only formats it."""

    today: dt.date
    session_day: int = Field(description="1 on day 1; 0 or less before the session opens.")
    scheduled_length_days: int = Field(gt=0, description="46 in odd years, 60 in even years.")
    days_to_crossover: int = Field(description="Negative once crossover has passed.")
    days_to_adjournment: int = Field(description="Negative once the session has adjourned.")


class Preview(Contract):
    """Set on data that is not published forecasts: a local dry run of a model that is not live
    yet. The site shows `note` on every page."""

    note: str
    as_of: dt.date = Field(description="The day the preview's forecasts are as of.")


class Meta(Contract):
    schema_version: Version
    generated_at_utc: dt.datetime
    model_name: str
    model_version: str
    training_sessions: list[int] = Field(description="Session years the model learned from.")
    session_code: str
    session_year: int
    data_through_date: dt.date = Field(description="Last day the event history covers (D-50).")
    calendar: list[CalendarDate]
    session_clock: SessionClock
    counts: Counts
    preview: Preview | None = Field(description="Null for published forecasts.")
    data_notice: str | None = Field(
        description="Shown on every page when the forecasts rest on provisional data: Bills.csv "
        "set the as-of day because History.csv was not current yet (D-58 option B; the text is "
        "the owner's, config/site.yaml). Null otherwise."
    )
    download: Download = Field(description="The forecasts CSV of this run (D-09 columns).")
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


class OverdueRecord(Contract):
    bill_number: BillNumber
    deadline_date: dt.date
    days_past: int = Field(ge=0)


class PipelineLag(Contract):
    """How long the pipeline takes to put new LIS data on the site: from the newest hourly LIS
    file's Last-Modified to the deploy that carried it, over the last `window_days` (D-60)."""

    window_days: int = Field(gt=0)
    n_deploys: int = Field(gt=0, description="Deploys that carried newer LIS data.")
    median_minutes: float = Field(ge=0)
    p95_minutes: float = Field(ge=0, description="Nearest-rank 95th percentile.")
    max_minutes: float = Field(ge=0)
    target_minutes: int = Field(gt=0, description="The goal: within this in 95% of deploys.")
    share_within_target: float = Field(ge=0, le=1)


class StageTime(Contract):
    stage: str = Field(description="A step of this run, e.g. ingest or as-of build.")
    seconds: float = Field(ge=0)


class TableRows(Contract):
    table: str = Field(description="A table of the warehouse this run scored from.")
    rows: int = Field(ge=0)


class RunDay(Contract):
    """One Eastern day of live runs, from the run records in the private bucket (D-66)."""

    date: dt.date
    runs: int = Field(ge=0, description="Runs recorded that day.")
    failed: int = Field(ge=0)
    held: int = Field(ge=0, description="Runs whose as-of rule refused (forecasts held).")
    deploys: int = Field(ge=0, description="Deploys that went live.")
    longest_run_seconds: float | None = Field(ge=0, description="Null when no run timed itself.")
    median_lag_minutes: float | None = Field(
        ge=0, description="Median delay of that day's deploys that carried newer LIS data."
    )


class Status(Contract):
    schema_version: Version
    generated_at_utc: dt.datetime
    run_started_at_utc: dt.datetime
    run_seconds: float = Field(ge=0)
    data_through_date: dt.date
    stale_after_minutes: int = Field(gt=0, description="The site warns past this age.")
    lis_files: list[LisFile]
    pipeline_lag: PipelineLag | None = Field(
        description="The last 7 days of the pipeline's own delay; null before any measured deploy."
    )
    overdue_records: list[OverdueRecord] = Field(
        description="Bills still awaiting the record of the governor's action 7 or more days "
        "after the governor's deadline, for the owner to look up (owner, 2026-12-23; Phase 5 "
        "opens a GitHub issue from this list)."
    )
    stages: list[StageTime] = Field(
        description="This run's steps up to and including scoring, in order; empty when the "
        "run did not time them (a local or preview run)."
    )
    tables: list[TableRows] = Field(description="Rows per warehouse table this run scored from.")
    history: list[RunDay] = Field(
        description="The last 7 days of live runs, oldest first; empty before any live run."
    )


# ---------------------------------------------------------------- home.json
class LatestAction(Contract):
    date: dt.date
    text: str = Field(description="The LIS action text, as recorded.")


class Mover(Contract):
    bill_number: BillNumber
    title_short: str
    p_law: Probability
    change_24h: Change
    latest_action: LatestAction | None = Field(
        description="The bill's most recent recorded action on or before the forecast day: "
        "the event that most likely explains the move."
    )


class DocketItem(Contract):
    bill_number: BillNumber
    title_short: str
    committee: Committee
    p_law: Probability | None


class NewBill(Contract):
    bill_number: BillNumber
    title_short: str
    first_seen: dt.date = Field(description="Its first recorded action (filing).")
    p_law: Probability | None


class Home(Contract):
    schema_version: Version
    generated_at_utc: dt.datetime
    movers: list[Mover] = Field(
        max_length=10,
        description="Open bills whose p_law moved 1 point or more in 24 hours, "
        "biggest move first (ties by bill number).",
    )
    docket_date: dt.date = Field(description="The day of the dockets listed (session_clock.today).")
    on_docket: list[DocketItem] = Field(description="Bills on a committee docket that day.")
    new_since: dt.date = Field(description="New bills are those first seen on or after this day.")
    new_bills: list[NewBill] = Field(description="Newest first, then by bill number.")


# ---------------------------------------------------------------- the email digest (D-15)
DigestReason = Literal["stage_change", "moved", "hearing_tomorrow"]


class DigestItem(Contract):
    """One followed bill's news of the day: why it is in the digest and the event behind it."""

    bill_number: BillNumber
    title_short: str
    status: BillStatus
    stage_label: str
    p_law: Probability | None
    change_24h: Change | None
    reasons: list[DigestReason] = Field(min_length=1)
    event: LatestAction | None = Field(
        description="The recorded action of the digest day that changed its stage, if any."
    )
    hearing: Hearing | None = Field(description="Set when the bill is on tomorrow's docket.")


class Digest(Contract):
    """`digest/{digest_date}.json`: what the daily email may say about each bill. A bill is in
    it if its stage changed on the forecast day, its chance moved by 15 points or more, or it is
    on a committee docket the next day. The email service reads it; it holds no subscriber data."""

    schema_version: Version
    generated_at_utc: dt.datetime
    digest_date: dt.date = Field(description="The forecast day (status.json data_through_date).")
    hearings_for: dt.date = Field(description="The docket day counted as tomorrow.")
    min_move: float = Field(gt=0, lt=1, description="The smallest move that counts (0.15).")
    items: list[DigestItem] = Field(description="By bill number.")


# ---------------------------------------------------------------- committees and legislators
# Every rate and count here is a mart value copied as is (mart_committee_bi, mart_legislator_bi):
# the site has one definition per number and only formats it. model/reconcile.py checks each
# figure against its mart row before a tree is published. A rate is null when its denominator
# is 0; its count always travels with it, so the site can show the number of bills beside it.
Rate = Annotated[float, Field(ge=0, le=1)]


class BillRef(Contract):
    bill_number: BillNumber
    title_short: str
    status: BillStatus
    p_law: Probability | None


class CommitteeSeason(Contract):
    """One mart_committee_bi row of a closed session (definitions in the mart's header)."""

    session_year: int
    n_bills_referred: int = Field(ge=0)
    n_killed: int = Field(ge=0)
    kill_rate: Rate | None
    n_no_vote_deaths: int = Field(ge=0)
    no_vote_death_rate: Rate | None
    n_killed_in_subcommittee: int = Field(ge=0)
    subcommittee_kill_share: Rate | None
    n_reported: int = Field(ge=0)
    n_reported_amended: int = Field(ge=0)
    friction_rate: Rate | None
    median_days_to_first_action: float | None
    n_stays_no_action: int = Field(ge=0)
    n_votes_party_known: int = Field(ge=0)
    party_line_vote_share: Rate | None


class CommitteeNow(Contract):
    """The live session's row: bills filed this session still in the committee, and its next
    scheduled deadline (estimated until the session's calendar is official)."""

    n_open_now: int = Field(ge=0)
    next_deadline: dt.date | None
    days_to_next_deadline: int | None


class CommitteeSummary(Contract):
    id: str = Field(pattern=r"^(house|senate)-[a-z0-9-]+$", description="URL slug.")
    family_key: str = Field(description="Committee family (D-40), stable across renames.")
    name: str
    chamber: Chamber
    is_money_committee: bool
    now: CommitteeNow | None
    comparison: CommitteeSeason | None = Field(
        description="The last closed session of the same length (odd years: short sessions)."
    )


class Committees(Contract):
    schema_version: Version
    generated_at_utc: dt.datetime
    session_year: int
    comparison_year: int | None
    committees: list[CommitteeSummary]


class CommitteeDetail(CommitteeSummary):
    schema_version: Version
    generated_at_utc: dt.datetime
    seasons: list[CommitteeSeason] = Field(description="Every closed session, oldest first.")
    bills: list[BillRef] = Field(description="Bills in the committee now, as on bill pages.")


class MemberSeason(Contract):
    """One mart_legislator_bi row of a closed session (definitions in the mart's header)."""

    session_year: int
    chamber: Chamber
    party: Party | None
    n_bills: int = Field(ge=0)
    n_m1: int = Field(ge=0)
    n_m2: int = Field(ge=0)
    n_m3: int = Field(ge=0)
    n_m4: int = Field(ge=0)
    rate_m1: Rate | None
    rate_m2: Rate | None
    rate_m3: Rate | None
    rate_m4: Rate | None
    chamber_median_rate_m1: Rate | None
    chamber_median_rate_m2: Rate | None
    chamber_median_rate_m3: Rate | None
    chamber_median_rate_m4: Rate | None
    rate_m1_vs_chamber: Change | None
    rate_m2_vs_chamber: Change | None
    rate_m3_vs_chamber: Change | None
    rate_m4_vs_chamber: Change | None
    party_median_rate_m1: Rate | None
    party_median_rate_m2: Rate | None
    party_median_rate_m3: Rate | None
    party_median_rate_m4: Rate | None
    n_party_members_with_bills: int | None = Field(ge=0)
    n_bills_bipartisan: int = Field(ge=0)
    bipartisan_copatron_index: Rate | None
    les_score: float | None = Field(ge=0)


class MemberSummary(Contract):
    id: str = Field(pattern=r"^[a-z0-9-]+$", description="URL slug of person_key.")
    person_key: str = Field(
        description="LegiScan people_id, or lis:<member id> for a member LegiScan lacks."
    )
    name: str
    chamber: Chamber
    party: Party | None
    district: str | None
    n_bills_now: int = Field(ge=0, description="Bills filed this session as chief patron.")
    comparison: MemberSeason | None = Field(
        description="The latest closed session, if the member served then."
    )


class Legislators(Contract):
    schema_version: Version
    generated_at_utc: dt.datetime
    session_year: int
    comparison_year: int | None
    min_bills_to_rank: int = Field(gt=0, description="Members with fewer bills are not ranked.")
    members: list[MemberSummary]


class MemberDetail(MemberSummary):
    schema_version: Version
    generated_at_utc: dt.datetime
    seasons: list[MemberSeason] = Field(description="Every closed session served, oldest first.")
    bills: list[BillRef] = Field(description="This session's bills as chief patron.")


# ---------------------------------------------------------------- downloads
class Download(Contract):
    path: str = Field(description="Under /data/, e.g. downloads/bill_odds_2027_forecasts.csv.")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bytes: int = Field(gt=0)
    rows: int = Field(ge=0)


# ---------------------------------------------------------------- scorecard
# Accuracy numbers copied from the committed reports (model/scorecard.py), never recomputed.
Checkpoint = Literal["at_filing", "launch", "crossover_eve", "adjournment_eve"]


class Interval(Contract):
    lo: float
    hi: float


class Estimate(Interval):
    """A value with its 95% bootstrap interval (companion clusters, D-42)."""

    value: float


class ReliabilityBin(Contract):
    lo: float
    hi: float
    n: int = Field(gt=0)
    mean_p: Probability
    observed: Rate
    wilson_lo: Rate
    wilson_hi: Rate


class TestCheckpoint(Contract):
    checkpoint: Checkpoint
    n_bills: int = Field(gt=0)
    n_clusters: int = Field(gt=0)
    base_rate: Rate
    brier: Estimate
    brier_b1: float
    brier_b2: float
    brier_b3: float
    brier_minus_b3: Interval
    log_loss: float
    log_loss_b3: float
    log_loss_minus_b3: Interval
    auc: float
    auc_b3: float
    ece: Estimate
    verdict: Literal["beats B3", "loses to B3", "no clear difference"]
    reliability: list[ReliabilityBin]


class PartyGap(Contract):
    """Calibration-in-the-large by patron party: mean forecast minus observed rate."""

    checkpoint: Checkpoint
    party: Party
    n_bills: int = Field(gt=0)
    observed: Rate
    gap: float
    gap_b3: float


class Subgroup(Contract):
    """The staged model's calibration-in-the-large in one subgroup of the 2026 test: mean
    forecast minus observed rate (gap), with the Brier score. flag marks a gap the pre-registered
    plan calls large (over 5 points). Copied from reports/test_2026/result.json ("breakdowns")."""

    group: Literal["is_senate_bill", "patron_is_majority", "is_prefiled", "is_carryover"]
    value: bool
    checkpoint: Checkpoint
    n_bills: int = Field(gt=0)
    mean_p: Rate
    observed: Rate
    gap: float
    brier: float
    flag: bool


class TestResult(Contract):
    session_year: int
    run_utc: dt.datetime
    commit: str = Field(pattern=r"^[0-9a-f]{7}$")
    train_years: list[int]
    checkpoints: list[TestCheckpoint]
    party: list[PartyGap]
    subgroups: list[Subgroup]


class BacktestScore(Contract):
    checkpoint: Checkpoint
    model: Literal["staged", "direct_lr", "B1", "B2", "B3"]
    n_bills: int = Field(gt=0)
    brier: Estimate
    log_loss: Estimate
    auc: Estimate
    brier_skill_vs_b3: Estimate


class BacktestDiff(Contract):
    """Staged minus B3, mean over folds, paired bootstrap (negative is better)."""

    checkpoint: Checkpoint
    brier: Estimate
    log_loss: Estimate


class FoldScore(Contract):
    checkpoint: Checkpoint
    fold: int
    labels: Literal["LegiScan", "LIS"]
    n_bills: int = Field(gt=0)
    base_rate: Rate
    brier: float
    brier_b3: float


class PooledBin(ReliabilityBin):
    checkpoint: Checkpoint


class Backtest(Contract):
    folds_from: int
    folds_to: int
    mean: list[BacktestScore]
    b3_differences: list[BacktestDiff]
    folds: list[FoldScore]
    reliability: list[PooledBin] = Field(description="Staged model, folds pooled.")


class Scorecard(Contract):
    schema_version: Version
    generated_at_utc: dt.datetime
    test: TestResult
    backtest: Backtest


# File name -> model, for the schema generator and the contract tests.
SCHEMAS: dict[str, type[Contract]] = {
    "meta": Meta,
    "status": Status,
    "bills_index": BillIndex,
    "bill": BillDetail,
    "home": Home,
    "committees": Committees,
    "committee": CommitteeDetail,
    "legislators": Legislators,
    "legislator": MemberDetail,
    "scorecard": Scorecard,
    "digest": Digest,
}
