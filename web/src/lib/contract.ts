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
const party = z.enum(["D", "R", "I"]);
const chamber = z.enum(["House", "Senate"]);

export const billStatus = z.enum(["open", "enacted", "failed", "incorporated", "continued"]);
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
});

export const billIndex = z.strictObject({
  schema_version: z.literal(1),
  generated_at_utc: utcTime,
  model_version: z.string(),
  session_code: z.string(),
  bills: z.array(indexRow),
});

const committee = z.strictObject({ name: z.string(), chamber });

export const billDetail = z.strictObject({
  ...indexRow.shape,
  schema_version: z.literal(1),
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
  stage_probabilities: z.null(), // reserved for a later phase
  trajectory: z.array(z.strictObject({ date: isoDate, p_law: probability })),
  drivers: z.array(z.string()).max(0), // reserved for a later phase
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
  schema_version: z.literal(1),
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
  counts: z.strictObject({
    bills: count,
    open: count,
    enacted: count,
    failed: count,
    incorporated: count,
    continued: count,
  }),
  site: z.strictObject({ name: z.string(), owner_name: z.string(), contact_email: z.string() }),
  attribution: z.string(),
  source_url: z.string(),
});

export const status = z.strictObject({
  schema_version: z.literal(1),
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
});

export type IndexRow = z.infer<typeof indexRow>;
export type BillIndex = z.infer<typeof billIndex>;
export type BillDetail = z.infer<typeof billDetail>;
export type Meta = z.infer<typeof meta>;
export type Status = z.infer<typeof status>;

// Schema file name in contracts/web/ -> zod schema. The contract test walks this map.
export const CONTRACTS = {
  bill: billDetail,
  bills_index: billIndex,
  meta,
  status,
} as const;
