// Odds over time: a summary sentence, the chart (drawn in the browser after the text), and the
// same data as a table, so the chart is never the only way to read it (WCAG; web rules).
import type { BillDetail } from "@/lib/contract";
import { formatDate, formatPercent } from "@/lib/format";
import { MIN_CHART_POINTS, markersOnLine, trajectorySummary } from "@/lib/trajectory";
import { OddsChart } from "./OddsChart";

export function OddsOverTime({ bill }: { bill: BillDetail }) {
  if (bill.trajectory.length === 0) return null;
  const summary = trajectorySummary(bill.trajectory);
  // With fewer than MIN_CHART_POINTS forecasts a line says nothing the sentence does not; the
  // summary and the table stand alone.
  const chart = bill.trajectory.length >= MIN_CHART_POINTS;
  const markers = markersOnLine(bill.trajectory, bill.events);
  const byDay = new Map<string, string[]>();
  // Actions between weekly forecasts (before day 1) are listed under the forecast before them,
  // with their own date.
  for (const m of markers) {
    const text = m.date === m.on ? m.text : `${formatDate(m.date)}: ${m.text}`;
    byDay.set(m.on, [...(byDay.get(m.on) ?? []), text]);
  }
  return (
    <section aria-labelledby="odds-heading" className="space-y-3">
      <h2 id="odds-heading" className="text-lg font-semibold">
        Odds over time
      </h2>
      <p className="max-w-prose text-slate-700">{summary}</p>
      {chart && <OddsChart trajectory={bill.trajectory} events={bill.events} label={summary} />}
      {chart && markers.length > 0 && (
        <p className="text-sm text-slate-600">Dots mark recorded actions; hover or tap one to read it.</p>
      )}
      <details className="text-sm" open={!chart}>
        <summary className="cursor-pointer">Forecasts and actions as a table</summary>
        <table className="mt-2 w-full border-collapse text-left">
          <caption className="sr-only">Each forecast day with its chance of becoming law and the actions recorded that day</caption>
          <thead className="border-b border-slate-300 text-xs uppercase tracking-wide text-slate-600">
            <tr>
              <th scope="col" className="py-1.5 pr-3 font-medium">Day</th>
              <th scope="col" className="py-1.5 pr-3 font-medium">Chance</th>
              <th scope="col" className="py-1.5 font-medium">Recorded actions</th>
            </tr>
          </thead>
          <tbody>
            {[...bill.trajectory].reverse().map((t) => (
              <tr key={t.date} className="border-b border-slate-100 align-top">
                <td className="num py-1.5 pr-3 whitespace-nowrap">{formatDate(t.date)}</td>
                <td className="pct py-1.5 pr-3">{formatPercent(t.p_law)}</td>
                <td className="py-1.5 text-slate-700">{(byDay.get(t.date) ?? []).join("; ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </section>
  );
}
