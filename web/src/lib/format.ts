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

// A share of past bills, which can truly be 0% or 100% ("0 of 12 bills"), unlike an open
// bill's chance. Half-up rounding, as everywhere on the site.
export function sharePercent(rate: number): string {
  return `${Math.floor(rate * 100 + 0.5)}%`;
}

// A rate always travels with its count, so a reader sees how many bills it rests on
// (owner, 2026-12-23). The rate is the mart's value; the counts only describe it.
export function rateWithCount(rate: number | null, numerator: number, denominator: number, noun = "bills"): string {
  if (rate === null || denominator === 0) return `no ${noun}`;
  return `${sharePercent(rate)} (${numerator} of ${denominator})`;
}

export const TIER_LABEL: Record<NonNullable<IndexRow["tier"]>, string> = {
  likely: "Likely",
  toss_up: "Toss-up",
  long_shot: "Long shot",
};

export const STATUS_LABEL: Record<IndexRow["status"], string> = {
  open: "Open",
  awaiting_record: "Awaiting official record",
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

// The whole percentage the reader sees, as a number (half-up, clamped to 1-99 like formatPercent).
export function chamberName(c: "House" | "Senate"): string {
  return c === "House" ? "House of Delegates" : "Senate";
}

export function wholePercent(p: number): number {
  return Math.min(99, Math.max(1, Math.floor(p * 100 + 0.5)));
}

// "about 3 in 5": a natural frequency next to the percentage, because counts are easier to
// picture than percentages. It is computed from the whole percentage shown, so the two never
// disagree. The simplest fraction that is close enough wins; "close enough" shrinks near 0 and
// 100, where a 1-point error matters more (4% is "1 in 25", not "1 in 20").
const DENOMINATORS = [2, 3, 4, 5, 10, 20, 25, 50, 100];

export function naturalFrequency(p: number): string {
  const raw = Math.floor(p * 100 + 0.5);
  if (raw < 1) return "fewer than 1 in 100";
  if (raw > 99) return "more than 99 in 100";
  const q = raw / 100;
  const tolerance = Math.min(0.025, 0.2 * Math.min(q, 1 - q));
  for (const d of DENOMINATORS) {
    const n = Math.round(q * d);
    if (n >= 1 && n < d && Math.abs(n / d - q) <= tolerance + 1e-9) return `about ${n} in ${d}`;
  }
  return `about ${raw} in 100`;
}

// A probability change in whole points with a sign the eye and a screen reader both get:
// "+6 points", "−3 points" (a real minus sign), "no change" under half a point.
export function formatChange(change: number): string {
  const pts = Math.round(Math.abs(change) * 100);
  if (pts === 0) return "no change";
  return `${change > 0 ? "+" : "\u2212"}${pts} ${pts === 1 ? "point" : "points"}`;
}

type Awaiting = NonNullable<BillDetail["awaiting"]>;

const DEADLINE_NAME: Record<Awaiting["deadline"], string> = {
  crossover: "the crossover deadline",
  committee: "its committee's deadline",
  adjournment: "the end of the session",
  enrollment: "the deadline for passed bills to be enrolled",
  governor: "the governor's deadline to act",
};

// What the reader is told about a bill whose deadline has passed with nothing recorded yet.
// Neutral and literal: what passed, what has not been recorded, and what can still happen.
export function awaitingText(a: Awaiting): { headline: string; detail: string } {
  const when = formatDate(a.deadline_date);
  if (a.deadline === "governor") {
    return {
      headline: "Awaiting the official record of the governor's action",
      detail:
        `The governor's deadline to act (${when}) has passed, and the Legislative Information ` +
        "System has not yet recorded an action. A bill the governor does not act on becomes " +
        "law without a signature, so this bill is not counted as failed.",
    };
  }
  return {
    headline: "Awaiting official record",
    detail:
      `${capitalize(DEADLINE_NAME[a.deadline])} (${when}) has passed, and the Legislative ` +
      "Information System has not yet recorded what happened to this bill. It usually does " +
      "within a few days. Until then no forecast is shown.",
  };
}

function capitalize(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}

// "Day 12 of 46", "Starts in 21 days", "Adjourned": where the session stands on a day.
export function sessionDayText(clock: { session_day: number; scheduled_length_days: number }) {
  const { session_day: day, scheduled_length_days: length } = clock;
  if (day <= 0) {
    const until = 1 - day;
    return until === 1 ? "Session opens tomorrow" : `Session opens in ${until} days`;
  }
  if (day > length) return "Scheduled session days are over";
  return `Day ${day} of ${length}`;
}

// "in 12 days", "today", "passed": a countdown to a calendar date.
export function countdownText(days: number): string {
  if (days > 1) return `in ${days} days`;
  if (days === 1) return "tomorrow";
  if (days === 0) return "today";
  return "passed";
}
