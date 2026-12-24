// The odds-over-time data, prepared for the chart and its text alternative. Pure functions.
import type { BillDetail } from "./contract";
import { formatDate, formatPercent } from "./format";

type Point = BillDetail["trajectory"][number];

export const MIN_CHART_POINTS = 3;
type Event = BillDetail["events"][number];

// `on`: the forecast day the marker sits on (its own date, or the latest earlier forecast day).
export type Marker = Event & { p_law: number; on: string };

// Each event sits on the line at the forecast of its day, or of the latest earlier forecast
// day (events between weekly forecasts before the session). Events before the first forecast,
// or of a kind that ends the bill's forecasts, have no point on the line and are left out.
export function markersOnLine(trajectory: Point[], events: Event[]): Marker[] {
  const out: Marker[] = [];
  for (const e of events) {
    let at: Point | null = null;
    for (const t of trajectory) {
      if (t.date <= e.date) at = t;
      else break;
    }
    if (at !== null) out.push({ ...e, p_law: at.p_law, on: at.date });
  }
  return out;
}

// One or two sentences that say what the chart shows, for everyone (and for screen readers,
// for whom the chart itself is hidden).
export function trajectorySummary(trajectory: Point[]): string {
  if (trajectory.length === 0) return "There are no forecasts for this bill yet.";
  const first = trajectory[0];
  const last = trajectory[trajectory.length - 1];
  if (trajectory.length === 1) {
    return `One forecast so far: ${formatPercent(last.p_law)} on ${formatDate(last.date)}.`;
  }
  let hi = first;
  let lo = first;
  for (const t of trajectory) {
    if (t.p_law > hi.p_law) hi = t;
    if (t.p_law < lo.p_law) lo = t;
  }
  const move = `From ${formatPercent(first.p_law)} on ${formatDate(first.date)} to ${formatPercent(last.p_law)} on ${formatDate(last.date)}, over ${trajectory.length} forecasts.`;
  if (formatPercent(hi.p_law) === formatPercent(lo.p_law)) return move;
  return `${move} Highest ${formatPercent(hi.p_law)} (${formatDate(hi.date)}), lowest ${formatPercent(lo.p_law)} (${formatDate(lo.date)}).`;
}

// Axis ticks for a date axis: whole days, weeks or months, never hours. The finest step that
// keeps at most `max` ticks wins. Dates are ISO days; ticks are returned as ISO days too.
const DAY_STEPS = [1, 2, 7, 14];
const MONTH_STEPS = [1, 2, 3, 6];

function addDays(iso: string, n: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

export function dayTicks(first: string, last: string, max: number): { ticks: string[]; unit: "day" | "month" } {
  for (const step of DAY_STEPS) {
    const ticks: string[] = [];
    for (let d = first; d <= last; d = addDays(d, step)) ticks.push(d);
    if (ticks.length <= max) return { ticks, unit: "day" };
  }
  for (const step of MONTH_STEPS) {
    const ticks: string[] = [];
    const start = new Date(`${first}T00:00:00Z`);
    let y = start.getUTCFullYear();
    let m = start.getUTCMonth() + 1; // the first whole month inside the range
    for (;;) {
      if (m > 11) {
        y += Math.floor(m / 12);
        m %= 12;
      }
      const iso = `${y}-${String(m + 1).padStart(2, "0")}-01`;
      if (iso > last) break;
      ticks.push(iso);
      m += step;
    }
    if (ticks.length <= max) return { ticks, unit: "month" };
  }
  return { ticks: [first, last], unit: "day" };
}
