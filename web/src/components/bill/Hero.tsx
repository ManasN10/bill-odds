// The top of a bill page: what the bill is, and the one number (or the outcome) a reader came for.
import type { BillDetail } from "@/lib/contract";
import { awaitingText, formatDate, formatPercent, naturalFrequency, outcomeText } from "@/lib/format";
import { ChangeBadge, TierBadge } from "../Forecast";
import { FollowButton } from "./FollowButton";

const OUTCOME_STYLE: Record<NonNullable<BillDetail["outcome"]>["status"], string> = {
  enacted: "bg-emerald-50 text-emerald-950 ring-emerald-200",
  failed: "bg-slate-100 text-slate-900 ring-slate-300",
  incorporated: "bg-slate-100 text-slate-900 ring-slate-300",
  continued: "bg-slate-100 text-slate-900 ring-slate-300",
};

export function Hero({ bill }: { bill: BillDetail }) {
  return (
    <header className="space-y-4">
      <div className="space-y-1">
        <p className="flex flex-wrap items-center gap-2 text-sm text-slate-600">
          <span>{bill.chamber} bill</span>
          <span aria-hidden="true">·</span>
          <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-800 ring-1 ring-slate-200">
            <span className="sr-only">Stage: </span>
            {bill.stage_label}
          </span>
          {bill.is_carryover && (
            <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-800 ring-1 ring-slate-200">
              Continued from the 2026 session
            </span>
          )}
        </p>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <h1 className="min-w-0 flex-1 text-2xl font-semibold tracking-tight sm:text-3xl">
            {bill.bill_number}: {bill.title_short}
          </h1>
          {bill.outcome === null && <FollowButton billNumber={bill.bill_number} />}
        </div>
      </div>

      <section aria-labelledby="forecast-heading" className="rounded-lg border border-slate-200 p-4 sm:p-5">
        <h2 id="forecast-heading" className="sr-only">
          Forecast
        </h2>
        {bill.p_law !== null && bill.tier !== null ? (
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
              <p className="flex items-baseline gap-2">
                <span className="pct text-5xl font-semibold leading-none">{formatPercent(bill.p_law)}</span>
                <span className="text-slate-700">chance of becoming law</span>
              </p>
              <TierBadge tier={bill.tier} />
              {bill.p_law_change_24h !== null && <ChangeBadge change={bill.p_law_change_24h} suffix=" in 24 hours" />}
            </div>
            <p className="text-slate-700">{capitalize(naturalFrequency(bill.p_law))} bills in a position like this one become law.</p>
            {bill.forecast_as_of && (
              <p className="text-sm text-slate-600">
                Forecast for the end of <span className="num">{formatDate(bill.forecast_as_of)}</span>.
              </p>
            )}
          </div>
        ) : bill.awaiting ? (
          <AwaitingRecord awaiting={bill.awaiting} />
        ) : (
          bill.outcome && (
            <p className={`inline-block rounded-md px-3 py-2 text-lg font-medium ring-1 ${OUTCOME_STYLE[bill.outcome.status]}`}>
              {outcomeText(bill.outcome)}
            </p>
          )
        )}
      </section>
    </header>
  );
}

function AwaitingRecord({ awaiting }: { awaiting: NonNullable<BillDetail["awaiting"]> }) {
  const t = awaitingText(awaiting);
  return (
    <div className="space-y-1">
      <p className="text-lg font-medium">{t.headline}</p>
      <p className="max-w-prose text-slate-700">{t.detail}</p>
    </div>
  );
}

function capitalize(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}
