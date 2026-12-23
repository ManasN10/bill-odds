import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { BillView } from "@/components/bill/BillView";
import { getBill, getIndex } from "@/lib/data";
import { formatPercent } from "@/lib/format";
import { byChance, PAGE_SIZE } from "@/lib/sort";

// Bill pages are rendered on demand (D-51). Building all ~3,500 ahead would produce about 110 MB
// and 17,500 files per deploy, above the CLI upload limits of Vercel's free plan. So the build
// prerenders only the bills the home page shows first, and every other bill page is rendered on
// its first visit, then cached. Each pipeline run is a new deployment with its own data, so a
// cached page never needs refreshing within a deployment: revalidate = false.
export const dynamicParams = true;
export const revalidate = false;

export async function generateStaticParams() {
  const index = await getIndex();
  return [...index.bills]
    .sort(byChance)
    .slice(0, PAGE_SIZE)
    .map((b) => ({ billNumber: b.bill_number }));
}

export async function generateMetadata({ params }: PageProps<"/bill/[billNumber]">): Promise<Metadata> {
  const { billNumber } = await params;
  const bill = await getBill(billNumber);
  if (!bill) return { title: "Bill not found" };
  const chance = bill.p_law !== null ? `${formatPercent(bill.p_law)} chance of becoming law. ` : "";
  return {
    title: `${bill.bill_number}: ${bill.title_short}`,
    description: `${chance}${bill.stage_label}. ${bill.title_short}`,
  };
}

export default async function BillPage({ params }: PageProps<"/bill/[billNumber]">) {
  const { billNumber } = await params;
  const bill = await getBill(billNumber);
  if (!bill) notFound();
  return <BillView bill={bill} />;
}
