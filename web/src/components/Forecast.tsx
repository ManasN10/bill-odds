// The probability or the outcome for one bill, as text first. Color only reinforces the tier
// label, which is always written out (color is never the only signal).
import type { IndexRow } from "@/lib/contract";
import { formatChange, formatPercent, STATUS_LABEL, TIER_LABEL } from "@/lib/format";

const TIER_STYLE: Record<NonNullable<IndexRow["tier"]>, string> = {
  likely: "bg-emerald-50 text-emerald-900 ring-emerald-200",
  toss_up: "bg-amber-50 text-amber-900 ring-amber-200",
  long_shot: "bg-slate-100 text-slate-800 ring-slate-300",
};

export function TierBadge({ tier }: { tier: NonNullable<IndexRow["tier"]> }) {
  return (
    <span className={`inline-block rounded px-1.5 py-0.5 text-xs font-medium ring-1 ${TIER_STYLE[tier]}`}>
      {TIER_LABEL[tier]}
    </span>
  );
}

// A 24-hour change, written out ("+6 points") with an arrow that is decoration only.
export function ChangeBadge({ change, suffix = "" }: { change: number; suffix?: string }) {
  const text = formatChange(change);
  if (text === "no change") return null;
  return (
    <span className="pct inline-flex items-center gap-0.5 whitespace-nowrap text-xs font-medium text-slate-700">
      <span aria-hidden="true">{change > 0 ? "\u25B2" : "\u25BC"}</span>
      {text}
      {suffix}
    </span>
  );
}

// Compact form for the bill list: "43% Toss-up", or the outcome for a resolved bill.
export function ForecastCell({ row }: { row: Pick<IndexRow, "p_law" | "tier" | "status" | "p_law_change_24h"> }) {
  if (row.p_law === null || row.tier === null) {
    const waiting = row.status === "awaiting_record";
    return (
      <span className={`text-sm ${waiting ? "font-medium text-slate-800" : "text-slate-700"}`}>
        {STATUS_LABEL[row.status]}
      </span>
    );
  }
  return (
    <span className="inline-flex flex-wrap items-center gap-x-2 gap-y-0.5">
      <span className="pct w-11 text-right font-semibold">{formatPercent(row.p_law)}</span>
      <TierBadge tier={row.tier} />
      {row.p_law_change_24h !== null && <ChangeBadge change={row.p_law_change_24h} suffix=" today" />}
    </span>
  );
}
