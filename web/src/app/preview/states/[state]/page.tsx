// Preview-only: one bill-page state (see ../page.tsx). The base bill is the open bill with the
// most co-patrons among those with drivers, so the page shows as much as a real page can.
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { BillView } from "@/components/bill/BillView";
import { getBill, getIndex, getMeta } from "@/lib/data";
import { STATE_TITLES, type StateName, STATES, stateFixture } from "@/lib/fixtures";

export const dynamicParams = false;

export async function generateStaticParams() {
  const meta = await getMeta();
  return meta.preview ? STATES.map((state) => ({ state })) : [];
}

export const metadata: Metadata = { robots: { index: false } };

async function baseBill() {
  const index = await getIndex();
  const open = index.bills.filter((b) => b.p_law !== null).slice(0, 60);
  const bills = (await Promise.all(open.map((b) => getBill(b.bill_number)))).filter((b) => b?.drivers);
  return bills.sort((a, b) => b!.patrons.length - a!.patrons.length || a!.bill_number.localeCompare(b!.bill_number))[0];
}

export default async function StatePage({ params }: PageProps<"/preview/states/[state]">) {
  const { state } = await params;
  const meta = await getMeta();
  if (!meta.preview || !STATES.includes(state as StateName)) notFound();
  const base = await baseBill();
  if (!base) notFound();
  const name = state as StateName;
  return (
    <div className="space-y-4">
      <p className="rounded border border-dashed border-slate-400 px-3 py-2 text-sm text-slate-700">
        State preview: <strong>{STATE_TITLES[name]}</strong>. Based on {base.bill_number}; not real data for this state.
      </p>
      <BillView
        bill={stateFixture(base, name)}
        contactEmail={meta.site.contact_email}
        placement={name === "open-collapsed-drivers" ? "collapsed_below" : "card_below_forecast"}
      />
    </div>
  );
}
