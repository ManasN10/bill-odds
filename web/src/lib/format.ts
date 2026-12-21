// How numbers, dates and labels appear on the site (rules in D-51 and the site's style guide).
import type { BillDetail, IndexRow } from "./contract";

// Whole percentage with half-up rounding, the same as model/web_contract.py's percent(). An open
// bill never shows 0% or 100%: below 0.5% reads "<1%", at or above 99.5% reads ">99%".
export function formatPercent(p: number): string {
  const pct = Math.floor(p * 100 + 0.5);
  if (pct < 1) return "<1%";
  if (pct > 99) return ">99%";
  return `${pct}%`;
}

export const TIER_LABEL: Record<NonNullable<IndexRow["tier"]>, string> = {
  likely: "Likely",
  toss_up: "Toss-up",
  long_shot: "Long shot",
};

export const STATUS_LABEL: Record<IndexRow["status"], string> = {
  open: "Open",
  enacted: "Became law",
  failed: "Did not pass",
  incorporated: "Merged into another bill",
  continued: "Continued to next session",
};

// Reader-facing wording for how a bill was settled (label_bill_outcome.resolution_reason).
const REASON_LABEL: Record<string, string> = {
  governor_approved: "approved by the governor",
  enacted_reenrolled: "enacted after the General Assembly accepted the governor's amendments",
  chapter_text: "enacted",
  left_in_committee: "left in committee at the deadline",
  committee_pbi: "passed by indefinitely in committee",
  committee_defeated: "defeated in committee",
  continued: "continued to the next session",
  incorporated: "incorporated into another bill",
  stricken: "stricken at the patron's request",
  deadline_passed: "no action before the deadline",
  veto_sustained: "vetoed; the veto was sustained",
  veto_not_overridden: "vetoed; the veto was not overridden",
  floor_defeated: "defeated on the floor",
  no_further_action: "no further action",
};

export function outcomeText(outcome: NonNullable<BillDetail["outcome"]>): string {
  const how = REASON_LABEL[outcome.reason] ?? outcome.reason.replaceAll("_", " ");
  const chapter = outcome.chapter_number ? `, Chapter ${outcome.chapter_number}` : "";
  const into = outcome.incorporated_into ? ` (${outcome.incorporated_into})` : "";
  return `${STATUS_LABEL[outcome.status]}: ${how}${into}${chapter}, ${formatDate(outcome.date)}.`;
}

// LIS dates are Eastern calendar dates with no time of day; format them without a time zone shift.
export function formatDate(isoDate: string): string {
  const [y, m, d] = isoDate.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

// Timestamps are stored in UTC and shown in Eastern time.
export function formatTimestamp(isoUtc: string): string {
  return new Date(isoUtc).toLocaleString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZone: "America/New_York",
    timeZoneName: "short",
  });
}

export function patronText(name: string | null, party: string | null): string {
  if (!name) return "Patron not listed";
  return party ? `${name} (${party})` : name;
}
