// The website's side of the data contract (D-51).
//
// The pipeline's pydantic models (model/web_contract.py) are the source; their JSON Schemas are
// committed in contracts/web/. These zod schemas must describe exactly the same shapes:
// src/lib/contract.test.ts compares them with the committed schema files key by key, and parses
// the shared example payloads. data.ts parses every file with these at build time, so a file that
// breaks the contract fails the build instead of rendering a wrong page.
import { z } from "zod";

const isoDate = z.iso.date(); // "2027-01-13": an Eastern calendar date, as LIS records it
const utcTime = z.iso.datetime(); // "2027-01-13T15:00:00Z"
// An open bill's probability is strictly between 0 and 1: the model is never certain.
const probability = z.number().gt(0).lt(1);
// A change of a probability (0.059 = 5.9 points), either way.
const change = z.number().gt(-1).lt(1);
const party = z.enum(["D", "R", "I"]);
const version = z.literal(2);
const chamber = z.enum(["House", "Senate"]);

// awaiting_record: a deadline passed and LIS has not yet recorded what happened. No probability,
// and never "failed": an enrolled bill can become law without the governor's signature.
export const billStatus = z.enum([
  "open",
  "awaiting_record",
  "enacted",
  "failed",
  "incorporated",
  "continued",
]);
export const tier = z.enum(["likely", "toss_up", "long_shot"]);

export const indexRow = z.strictObject({
  bill_number: z.string().regex(/^(HB|SB)[1-9][0-9]*$/),
  title_short: z.string(),
  chamber,
  patron_name: z.string().nullable(),
  patron_party: party.nullable(),
  stage: z.int().min(0).max(4),
  stage_label: z.string(),
  p_law: probability.nullable(),
  tier: tier.nullable(),
  status: billStatus,
  is_carryover: z.boolean(),
  updated_at: isoDate,
  p_law_change_24h: change.nullable(),
});

export const billIndex = z.strictObject({
  schema_version: version,
  generated_at_utc: utcTime,
  model_version: z.string(),
  session_code: z.string(),
  bills: z.array(indexRow),
});

const committee = z.strictObject({ name: z.string(), chamber });
const driver = z.strictObject({
  group: z.string(),
  effect: change,
  text: z.string(),
});

export const billDetail = z.strictObject({
  ...indexRow.shape,
  schema_version: version,
  model_version: z.string(),
  generated_at_utc: utcTime,
  title_full: z.string(),
  lis_url: z.string(),
  summaries: z.strictObject({
    introduced: z.string().nullable(),
    latest: z.string().nullable(),
  }),
  patrons: z.array(
    z.strictObject({
      name: z.string(),
      party: party.nullable(),
      role: z.enum(["chief_patron", "chief_co_patron", "co_patron"]),
    }),
  ),
  committee: committee.nullable(),
  next_hearing: z.strictObject({ date: isoDate, committee }).nullable(),
  committee_record: z
    .strictObject({
      session_year: z.int(),
      n_bills_referred: z.int().min(0),
      kill_rate: z.number().min(0).max(1),
      no_vote_death_rate: z.number().min(0).max(1),
    })
    .nullable(),
  companions: z.array(indexRow.shape.bill_number),
  events: z
    .array(
      z.strictObject({
        date: isoDate,
        kind: z.enum([
          "filed",
          "referred",
          "subcommittee",
          "committee",
          "floor",
          "enrolled",
          "governor",
          "law",
          "ended",
        ]),
        text: z.string(),
      }),
    )
    .max(60),
  forecast_as_of: isoDate.nullable(),
  // Conditional: p2 is the chance of passing the chamber once reported, and so on. A stage the
  // bill has cleared is null. Null for the baseline, which has no stages.
  stage_probabilities: z
    .strictObject({
      p1: probability.nullable(),
      p2: probability.nullable(),
      p3: probability.nullable(),
      p4: probability.nullable(),
    })
    .nullable(),
  trajectory: z.array(z.strictObject({ date: isoDate, p_law: probability })),
  drivers: z
    .strictObject({
      up: z.array(driver).max(3),
      down: z.array(driver).max(3),
      note: z.string(),
    })
    .nullable(),
  awaiting: z
    .strictObject({
      deadline: z.enum([
        "crossover",
        "committee",
        "adjournment",
        "enrollment",
        "governor",
      ]),
      deadline_date: isoDate,
    })
    .nullable(),
  outcome: z
    .strictObject({
      status: z.enum(["enacted", "failed", "incorporated", "continued"]),
      date: isoDate,
      reason: z.string(),
      chapter_number: z.int().nullable(),
      incorporated_into: z.string().nullable(),
    })
    .nullable(),
});

const count = z.int().min(0);

export const meta = z.strictObject({
  schema_version: version,
  generated_at_utc: utcTime,
  model_name: z.string(),
  model_version: z.string(),
  training_sessions: z.array(z.int()),
  session_code: z.string(),
  session_year: z.int(),
  data_through_date: isoDate,
  calendar: z.array(
    z.strictObject({
      key: z.string(),
      label: z.string(),
      date: isoDate,
      status: z.enum(["official", "estimated", "verify"]),
    }),
  ),
  session_clock: z.strictObject({
    today: isoDate,
    session_day: z.int(),
    scheduled_length_days: z.int().gt(0),
    days_to_crossover: z.int(),
    days_to_adjournment: z.int(),
  }),
  counts: z.strictObject({
    bills: count,
    open: count,
    awaiting_record: count,
    enacted: count,
    failed: count,
    incorporated: count,
    continued: count,
  }),
  preview: z.strictObject({ note: z.string(), as_of: isoDate }).nullable(),
  data_notice: z.string().nullable(),
  download: z.strictObject({
    path: z.string(),
    sha256: z.string().regex(/^[0-9a-f]{64}$/),
    bytes: z.int().gt(0),
    rows: z.int().min(0),
  }),
  site: z.strictObject({
    name: z.string(),
    url: z.string(),
    owner_name: z.string(),
    contact_email: z.string(),
  }),
  attribution: z.string(),
  source_url: z.string(),
});

export const status = z.strictObject({
  schema_version: version,
  generated_at_utc: utcTime,
  run_started_at_utc: utcTime,
  run_seconds: z.number().min(0),
  data_through_date: isoDate,
  stale_after_minutes: z.int().gt(0),
  lis_files: z.array(
    z.strictObject({
      file: z.string(),
      http_status: z.int(),
      last_modified_utc: utcTime.nullable(),
      last_checked_utc: utcTime,
      age_minutes: z.int().nullable(),
    }),
  ),
  pipeline_lag: z
    .strictObject({
      window_days: z.int().gt(0),
      n_deploys: z.int().gt(0),
      median_minutes: z.number().min(0),
      p95_minutes: z.number().min(0),
      max_minutes: z.number().min(0),
      target_minutes: z.int().gt(0),
      share_within_target: z.number().min(0).max(1),
    })
    .nullable(),
  overdue_records: z.array(
    z.strictObject({
      bill_number: indexRow.shape.bill_number,
      deadline_date: isoDate,
      days_past: z.int().min(0),
    }),
  ),
  stages: z.array(z.strictObject({ stage: z.string(), seconds: z.number().min(0) })),
  tables: z.array(z.strictObject({ table: z.string(), rows: z.int().min(0) })),
  history: z.array(
    z.strictObject({
      date: isoDate,
      runs: z.int().min(0),
      failed: z.int().min(0),
      held: z.int().min(0),
      deploys: z.int().min(0),
      longest_run_seconds: z.number().min(0).nullable(),
      median_lag_minutes: z.number().min(0).nullable(),
    }),
  ),
});

const billRef = {
  bill_number: indexRow.shape.bill_number,
  title_short: z.string(),
};

export const home = z.strictObject({
  schema_version: version,
  generated_at_utc: utcTime,
  movers: z
    .array(
      z.strictObject({
        ...billRef,
        p_law: probability,
        change_24h: change,
        latest_action: z
          .strictObject({ date: isoDate, text: z.string() })
          .nullable(),
      }),
    )
    .max(10),
  docket_date: isoDate,
  on_docket: z.array(
    z.strictObject({ ...billRef, committee, p_law: probability.nullable() }),
  ),
  new_since: isoDate,
  new_bills: z.array(
    z.strictObject({
      ...billRef,
      first_seen: isoDate,
      p_law: probability.nullable(),
    }),
  ),
});

// Committees and legislators: mart values as stored (rates in 0-1, null when the denominator
// is 0); the site formats them and never recomputes one.
const rate = z.number().min(0).max(1);
const billListItem = z.strictObject({
  bill_number: indexRow.shape.bill_number,
  title_short: z.string(),
  status: billStatus,
  p_law: probability.nullable(),
});

const committeeSeason = z.strictObject({
  session_year: z.int(),
  n_bills_referred: count,
  n_killed: count,
  kill_rate: rate.nullable(),
  n_no_vote_deaths: count,
  no_vote_death_rate: rate.nullable(),
  n_killed_in_subcommittee: count,
  subcommittee_kill_share: rate.nullable(),
  n_reported: count,
  n_reported_amended: count,
  friction_rate: rate.nullable(),
  median_days_to_first_action: z.number().nullable(),
  n_stays_no_action: count,
  n_votes_party_known: count,
  party_line_vote_share: rate.nullable(),
});

const committeeSummary = z.strictObject({
  id: z.string().regex(/^(house|senate)-[a-z0-9-]+$/),
  family_key: z.string(),
  name: z.string(),
  chamber,
  is_money_committee: z.boolean(),
  now: z
    .strictObject({
      n_open_now: count,
      next_deadline: isoDate.nullable(),
      days_to_next_deadline: z.int().nullable(),
    })
    .nullable(),
  comparison: committeeSeason.nullable(),
});

export const committees = z.strictObject({
  schema_version: version,
  generated_at_utc: utcTime,
  session_year: z.int(),
  comparison_year: z.int().nullable(),
  committees: z.array(committeeSummary),
});

export const committeeDetail = z.strictObject({
  ...committeeSummary.shape,
  schema_version: version,
  generated_at_utc: utcTime,
  seasons: z.array(committeeSeason),
  bills: z.array(billListItem),
});

const memberSeason = z.strictObject({
  session_year: z.int(),
  chamber,
  party: party.nullable(),
  n_bills: count,
  n_m1: count,
  n_m2: count,
  n_m3: count,
  n_m4: count,
  rate_m1: rate.nullable(),
  rate_m2: rate.nullable(),
  rate_m3: rate.nullable(),
  rate_m4: rate.nullable(),
  chamber_median_rate_m1: rate.nullable(),
  chamber_median_rate_m2: rate.nullable(),
  chamber_median_rate_m3: rate.nullable(),
  chamber_median_rate_m4: rate.nullable(),
  rate_m1_vs_chamber: change.nullable(),
  rate_m2_vs_chamber: change.nullable(),
  rate_m3_vs_chamber: change.nullable(),
  rate_m4_vs_chamber: change.nullable(),
  party_median_rate_m1: rate.nullable(),
  party_median_rate_m2: rate.nullable(),
  party_median_rate_m3: rate.nullable(),
  party_median_rate_m4: rate.nullable(),
  n_party_members_with_bills: count.nullable(),
  n_bills_bipartisan: count,
  bipartisan_copatron_index: rate.nullable(),
  les_score: z.number().min(0).nullable(),
});

const memberSummary = z.strictObject({
  id: z.string().regex(/^[a-z0-9-]+$/),
  person_key: z.string(),
  name: z.string(),
  chamber,
  party: party.nullable(),
  district: z.string().nullable(),
  n_bills_now: count,
  comparison: memberSeason.nullable(),
});

export const legislators = z.strictObject({
  schema_version: version,
  generated_at_utc: utcTime,
  session_year: z.int(),
  comparison_year: z.int().nullable(),
  min_bills_to_rank: z.int().gt(0),
  members: z.array(memberSummary),
});

export const memberDetail = z.strictObject({
  ...memberSummary.shape,
  schema_version: version,
  generated_at_utc: utcTime,
  seasons: z.array(memberSeason),
  bills: z.array(billListItem),
});

// Scorecard: accuracy numbers copied from the committed reports (model/scorecard.py).
const checkpoint = z.enum(["at_filing", "launch", "crossover_eve", "adjournment_eve"]);
const interval = z.strictObject({ lo: z.number(), hi: z.number() });
const estimate = z.strictObject({ value: z.number(), lo: z.number(), hi: z.number() });
const reliabilityBin = z.strictObject({
  lo: z.number(),
  hi: z.number(),
  n: z.int().gt(0),
  mean_p: probability,
  observed: rate,
  wilson_lo: rate,
  wilson_hi: rate,
});

export const scorecard = z.strictObject({
  schema_version: version,
  generated_at_utc: utcTime,
  test: z.strictObject({
    session_year: z.int(),
    run_utc: utcTime,
    commit: z.string().regex(/^[0-9a-f]{7}$/),
    train_years: z.array(z.int()),
    checkpoints: z.array(
      z.strictObject({
        checkpoint,
        n_bills: z.int().gt(0),
        n_clusters: z.int().gt(0),
        base_rate: rate,
        brier: estimate,
        brier_b1: z.number(),
        brier_b2: z.number(),
        brier_b3: z.number(),
        brier_minus_b3: interval,
        log_loss: z.number(),
        log_loss_b3: z.number(),
        log_loss_minus_b3: interval,
        auc: z.number(),
        auc_b3: z.number(),
        ece: estimate,
        verdict: z.enum(["beats B3", "loses to B3", "no clear difference"]),
        reliability: z.array(reliabilityBin),
      }),
    ),
    party: z.array(
      z.strictObject({
        checkpoint,
        party,
        n_bills: z.int().gt(0),
        observed: rate,
        gap: z.number(),
        gap_b3: z.number(),
      }),
    ),
    subgroups: z.array(
      z.strictObject({
        group: z.enum(["is_senate_bill", "patron_is_majority", "is_prefiled", "is_carryover"]),
        value: z.boolean(),
        checkpoint,
        n_bills: z.int().gt(0),
        mean_p: rate,
        observed: rate,
        gap: z.number(),
        brier: z.number(),
        flag: z.boolean(),
      }),
    ),
  }),
  backtest: z.strictObject({
    folds_from: z.int(),
    folds_to: z.int(),
    mean: z.array(
      z.strictObject({
        checkpoint,
        model: z.enum(["staged", "direct_lr", "B1", "B2", "B3"]),
        n_bills: z.int().gt(0),
        brier: estimate,
        log_loss: estimate,
        auc: estimate,
        brier_skill_vs_b3: estimate,
      }),
    ),
    b3_differences: z.array(z.strictObject({ checkpoint, brier: estimate, log_loss: estimate })),
    folds: z.array(
      z.strictObject({
        checkpoint,
        fold: z.int(),
        labels: z.enum(["LegiScan", "LIS"]),
        n_bills: z.int().gt(0),
        base_rate: rate,
        brier: z.number(),
        brier_b3: z.number(),
      }),
    ),
    reliability: z.array(z.strictObject({ ...reliabilityBin.shape, checkpoint })),
  }),
});

export type Scorecard = z.infer<typeof scorecard>;
export type Checkpoint = z.infer<typeof checkpoint>;
export type IndexRow = z.infer<typeof indexRow>;
export type BillIndex = z.infer<typeof billIndex>;
export type BillDetail = z.infer<typeof billDetail>;
export type Meta = z.infer<typeof meta>;
export type Status = z.infer<typeof status>;
export type Home = z.infer<typeof home>;
export type Committees = z.infer<typeof committees>;
export type CommitteeDetail = z.infer<typeof committeeDetail>;
export type CommitteeSeason = z.infer<typeof committeeSeason>;
export type Legislators = z.infer<typeof legislators>;
export type MemberDetail = z.infer<typeof memberDetail>;
export type MemberSeason = z.infer<typeof memberSeason>;

// The email digest of one day (D-15): what the daily email may say about each bill.
export const digest = z.strictObject({
  schema_version: version,
  generated_at_utc: utcTime,
  digest_date: isoDate,
  hearings_for: isoDate,
  min_move: z.number().gt(0).lt(1),
  items: z.array(
    z.strictObject({
      bill_number: indexRow.shape.bill_number,
      title_short: z.string(),
      status: billStatus,
      stage_label: z.string(),
      p_law: probability.nullable(),
      change_24h: change.nullable(),
      reasons: z.array(z.enum(["stage_change", "moved", "hearing_tomorrow"])).min(1),
      event: z.strictObject({ date: isoDate, text: z.string() }).nullable(),
      hearing: z.strictObject({ date: isoDate, committee }).nullable(),
    }),
  ),
});
export type Digest = z.infer<typeof digest>;

// Schema file name in contracts/web/ -> zod schema. The contract test walks this map.
export const CONTRACTS = {
  bill: billDetail,
  bills_index: billIndex,
  meta,
  status,
  home,
  committees,
  committee: committeeDetail,
  legislators,
  legislator: memberDetail,
  scorecard,
  digest,
} as const;
