// A whole bill page, from one contract payload. The route renders it for real bills; the
// preview-only states page renders it for every state a bill can be in.
import { EXPERIMENT_ON } from "@/lib/analytics";
import type { BillDetail } from "@/lib/contract";
import { DEFAULT_DRIVERS_PLACEMENT, type DriversPlacement } from "@/lib/flags";
import { formatTimestamp } from "@/lib/format";
import { BillTracking } from "./BillTracking";
import { DriversCard } from "./Drivers";
import { Hero } from "./Hero";
import { OddsOverTime } from "./OddsOverTime";
import { People } from "./People";
import { ReportIssue } from "./ReportIssue";
import { StageFunnel } from "./StageFunnel";
import { Summaries } from "./Summaries";

// With the experiment on (D-14, lib/experiment.ts), both placements are in the page and CSS
// shows the one for <html data-why-card>, set before the first paint: no layout shift, and
// without the attribute (experiment off, Do Not Track, no script) the open card shows.
export function BillView({
  bill,
  contactEmail,
  placement = DEFAULT_DRIVERS_PLACEMENT,
  experiment = EXPERIMENT_ON,
}: {
  bill: BillDetail;
  contactEmail: string;
  placement?: DriversPlacement;
  experiment?: boolean;
}) {
  const card = bill.drivers !== null && (experiment || placement === "card_below_forecast");
  const collapsed = bill.drivers !== null && (experiment || placement === "collapsed_below");
  return (
    <article className="space-y-8">
      <BillTracking billNumber={bill.bill_number} stage={bill.stage} tier={bill.tier} />
      <Hero bill={bill} />
      {card && (
        <div className={experiment ? "why-test" : undefined}>
          <DriversCard bill={bill} placement="card_below_forecast" />
        </div>
      )}
      <div className="grid grid-cols-1 gap-8 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div className="space-y-8">
          <StageFunnel bill={bill} />
          {/* D-14's control: collapsed, directly below the stage funnel. */}
          {collapsed && (
            <div className={experiment ? "why-control" : undefined}>
              <DriversCard bill={bill} placement="collapsed_below" />
            </div>
          )}
          <OddsOverTime bill={bill} />
          <Summaries bill={bill} />
        </div>
        <aside className="space-y-8">
          <People bill={bill} />
        </aside>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
        <p className="text-sm text-slate-600">
          Page data generated <span className="num">{formatTimestamp(bill.generated_at_utc)}</span>.
        </p>
        <ReportIssue billNumber={bill.bill_number} contactEmail={contactEmail} />
      </div>
    </article>
  );
}
