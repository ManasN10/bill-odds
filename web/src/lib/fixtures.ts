// Every state a bill page can be in, made from one real bill of the preview data, for the
// preview-only states page (app/preview/states). Each variant changes only the fields that
// define its state and is parsed with the contract, so it is a payload the pipeline could write.
import { type BillDetail, billDetail } from "./contract";

export type StateName =
  | "open"
  | "open-collapsed-drivers"
  | "open-baseline"
  | "open-carryover"
  | "awaiting-crossover"
  | "awaiting-governor"
  | "enacted"
  | "failed"
  | "incorporated"
  | "continued";

export const STATE_TITLES: Record<StateName, string> = {
  open: "Open, with stage chances and drivers (drivers card under the forecast)",
  "open-collapsed-drivers": "Open, drivers collapsed below the funnel (experiment variant)",
  "open-baseline": "Open, baseline forecast (no stages, no drivers) with a 24-hour move",
  "open-carryover": "Open, continued from 2026, in committee with a hearing",
  "awaiting-crossover": "Awaiting official record: crossover passed",
  "awaiting-governor": "Awaiting official record: governor's deadline passed",
  enacted: "Became law",
  failed: "Did not pass",
  incorporated: "Merged into another bill",
  continued: "Continued to the next session",
};

export const STATES = Object.keys(STATE_TITLES) as StateName[];

const resolved = { committee_record: null, p_law: null, tier: null, p_law_change_24h: null, stage_probabilities: null, drivers: null, forecast_as_of: null, committee: null, next_hearing: null };

export function stateFixture(base: BillDetail, state: StateName): BillDetail {
  const day = base.forecast_as_of ?? base.updated_at;
  const committee = { name: "Appropriations", chamber: base.chamber };
  const variants: Record<StateName, Partial<BillDetail>> = {
    open: {},
    "open-collapsed-drivers": {},
    "open-baseline": { stage_probabilities: null, drivers: null, p_law_change_24h: 0.06 },
    "open-carryover": {
      is_carryover: true,
      committee,
      next_hearing: { date: day, committee },
      committee_record: { session_year: 2025, n_bills_referred: 521, kill_rate: 0.342, no_vote_death_rate: 0.175 },
      companions: ["SB1"],
    },
    "awaiting-crossover": {
      ...resolved,
      status: "awaiting_record",
      awaiting: { deadline: "crossover", deadline_date: day },
    },
    "awaiting-governor": {
      ...resolved,
      status: "awaiting_record",
      stage: 3,
      stage_label: "Passed both chambers",
      awaiting: { deadline: "governor", deadline_date: day },
    },
    enacted: {
      ...resolved,
      status: "enacted",
      stage: 4,
      stage_label: "Became law",
      outcome: { status: "enacted", date: day, reason: "governor_approved", chapter_number: 123, incorporated_into: null },
    },
    failed: {
      ...resolved,
      status: "failed",
      outcome: { status: "failed", date: day, reason: "left_in_committee", chapter_number: null, incorporated_into: null },
    },
    incorporated: {
      ...resolved,
      status: "incorporated",
      outcome: { status: "incorporated", date: day, reason: "incorporated", chapter_number: null, incorporated_into: "HB1" },
    },
    continued: {
      ...resolved,
      status: "continued",
      outcome: { status: "continued", date: day, reason: "continued", chapter_number: null, incorporated_into: null },
    },
  };
  return billDetail.parse({ ...base, ...variants[state] });
}
