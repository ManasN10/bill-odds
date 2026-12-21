// The probability or the outcome for one bill, as text first. Color only reinforces the tier
// label, which is always written out (color is never the only signal).
import type { IndexRow } from "@/lib/contract";
import { formatPercent, STATUS_LABEL, TIER_LABEL } from "@/lib/format";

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

// Compact form for the bill list: "43% Toss-up", or the outcome for a resolved bill.
export function ForecastCell({ row }: { row: Pick<IndexRow, "p_law" | "tier" | "status"> }) {
  if (row.p_law === null || row.tier === null) {
    return <span className="text-sm text-slate-700">{STATUS_LABEL[row.status]}</span>;
  }
  return (
    <span className="inline-flex items-center gap-2 whitespace-nowrap">
      <span className="w-10 text-right font-semibold tabular-nums">{formatPercent(row.p_law)}</span>
      <TierBadge tier={row.tier} />
    </span>
  );
}
