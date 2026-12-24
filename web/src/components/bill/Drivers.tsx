// "Why the model thinks this": the factors that push this bill's chance up or down most, in
// plain English, each with its rough effect in points. Built in two placements for the Phase 5
// experiment (lib/flags.ts): a card right under the forecast, or a collapsed section lower down.
// The wording is the same in both; only where it sits and whether it starts open differ.
import type { BillDetail } from "@/lib/contract";
import { formatChange, formatDate } from "@/lib/format";
import type { DriversPlacement } from "@/lib/flags";

type Drivers = NonNullable<BillDetail["drivers"]>;

function List({ title, items, direction }: { title: string; items: Drivers["up"]; direction: "up" | "down" }) {
  if (items.length === 0) return null;
  return (
    <div>
      <h3 className="mb-2 text-sm font-semibold text-slate-700">{title}</h3>
      <ul className="space-y-2">
        {items.map((d) => (
          <li key={d.group} className="flex gap-3">
            <span
              className={`pct w-24 shrink-0 text-sm font-semibold ${direction === "up" ? "text-emerald-900" : "text-slate-800"}`}
            >
              {formatChange(d.effect)}
            </span>
            <span className="text-slate-800">{d.text}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Body({ drivers, asOf, placement }: { drivers: Drivers; asOf: string | null; placement: DriversPlacement }) {
  return (
    <div className="space-y-4" data-why-body={placement}>
      <List title="Pushing the chance up" items={drivers.up} direction="up" />
      <List title="Pushing the chance down" items={drivers.down} direction="down" />
      <p className="max-w-prose text-sm text-slate-600">
        {drivers.note}
        {asOf && (
          <>
            {" "}
            Factors as of <span className="num">{formatDate(asOf)}</span>.
          </>
        )}
      </p>
    </div>
  );
}

export function DriversCard({ bill, placement }: { bill: BillDetail; placement: DriversPlacement }) {
  if (!bill.drivers) return null;
  const heading = "Why the model thinks this";
  if (placement === "collapsed_below") {
    return (
      <details className="rounded-lg border border-slate-200 p-4" data-placement={placement}>
        <summary className="cursor-pointer text-lg font-semibold">{heading}</summary>
        <div className="mt-4">
          <Body drivers={bill.drivers} asOf={bill.forecast_as_of} placement={placement} />
        </div>
      </details>
    );
  }
  return (
    <section aria-labelledby="drivers-heading" className="rounded-lg border border-slate-200 p-4" data-placement={placement}>
      <h2 id="drivers-heading" className="mb-4 text-lg font-semibold">
        {heading}
      </h2>
      <Body drivers={bill.drivers} asOf={bill.forecast_as_of} placement={placement} />
    </section>
  );
}
