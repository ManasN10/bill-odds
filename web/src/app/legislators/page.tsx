import type { Metadata } from "next";
import { LegislatorTable } from "@/components/legislators/LegislatorTable";
import { getLegislators } from "@/lib/data";

export const metadata: Metadata = {
  title: "Legislators",
  description: "What happened to each Virginia legislator's bills, with the number of bills behind every rate.",
  alternates: { canonical: "/legislators" },
};

export default async function LegislatorsPage() {
  const data = await getLegislators();
  const year = data.comparison_year;
  return (
    <div className="space-y-6">
      <header className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight">Legislators</h1>
        <p className="max-w-3xl text-slate-700">
          What happened in {year} to the bills each member filed as chief patron. Every rate shows the number of bills
          behind it. A member with fewer than {data.min_bills_to_rank} bills that session is listed but never ranked,
          because a few bills say little. These are descriptions of past sessions, not grades, and not part of the
          forecast.
        </p>
      </header>
      <LegislatorTable data={data} />
      <dl className="grid max-w-3xl gap-x-6 gap-y-2 text-sm text-slate-700 sm:grid-cols-2">
        <div>
          <dt className="font-medium text-slate-900">Became law</dt>
          <dd>Bills the member filed as chief patron that received a chapter in the Acts of Assembly.</dd>
        </div>
        <div>
          <dt className="font-medium text-slate-900">Vs. chamber median</dt>
          <dd>The difference, in percentage points, from the median member of the same chamber that session.</dd>
        </div>
        <div>
          <dt className="font-medium text-slate-900">Bipartisan co-patrons</dt>
          <dd>Bills with at least one co-patron from another party.</dd>
        </div>
        <div>
          <dt className="font-medium text-slate-900">Effectiveness</dt>
          <dd>
            A simplified legislative effectiveness score after Volden and Wiseman: how far a member&apos;s bills
            advanced, relative to the chamber, where the chamber average is 1.00. Member pages explain it.
          </dd>
        </div>
      </dl>
    </div>
  );
}
