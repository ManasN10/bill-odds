import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { TierBadge } from "@/components/Forecast";
import { getBill, getIndex, getMeta } from "@/lib/data";
import { byChance, PAGE_SIZE } from "@/lib/sort";
import { formatDate, formatPercent, formatTimestamp, outcomeText, patronText } from "@/lib/format";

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

export async function generateMetadata({
  params,
}: PageProps<"/bill/[billNumber]">): Promise<Metadata> {
  const { billNumber } = await params;
  const bill = await getBill(billNumber);
  return { title: bill ? `${bill.bill_number}: ${bill.title_short}` : "Bill not found" };
}

export default async function BillPage({ params }: PageProps<"/bill/[billNumber]">) {
  const { billNumber } = await params;
  const [bill, meta] = await Promise.all([getBill(billNumber), getMeta()]);
  if (!bill) notFound();
  const years = meta.training_sessions;
  const coPatrons = bill.patrons.filter((p) => p.role !== "chief_patron");

  return (
    <article className="space-y-6">
      <header className="space-y-1">
        <p className="text-sm text-slate-600">
          {bill.chamber} bill{bill.is_carryover ? " · continued from the 2026 session" : ""}
        </p>
        <h1 className="text-2xl font-semibold tracking-tight">
          {bill.bill_number}: {bill.title_short}
        </h1>
      </header>

      <section aria-labelledby="forecast-heading" className="rounded-lg border border-slate-200 p-4">
        <h2 id="forecast-heading" className="sr-only">
          Forecast
        </h2>
        {bill.p_law !== null && bill.tier !== null ? (
          <div className="flex flex-wrap items-center gap-3">
            <p>
              <span className="text-4xl font-semibold tabular-nums">{formatPercent(bill.p_law)}</span>{" "}
              <span className="text-slate-700">chance of becoming law</span>
            </p>
            <TierBadge tier={bill.tier} />
          </div>
        ) : (
          bill.outcome && <p className="text-lg font-medium">{outcomeText(bill.outcome)}</p>
        )}
        {bill.p_law !== null && (
          <p className="mt-2 max-w-prose text-sm text-slate-600">
            How this is estimated, for now: the share of bills at the same stage, in sessions of the
            same length ({years[0]}–{years[years.length - 1]}), that became law. A fuller model
            replaces this baseline before the session starts.
          </p>
        )}
      </section>

      <dl className="grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-[max-content_1fr]">
        <dt className="font-medium text-slate-600">Stage</dt>
        <dd>{bill.stage_label}</dd>
        <dt className="font-medium text-slate-600">Chief patron</dt>
        <dd>{patronText(bill.patron_name, bill.patron_party)}</dd>
        {coPatrons.length > 0 && (
          <>
            <dt className="font-medium text-slate-600">Co-patrons</dt>
            <dd className="tabular-nums">
              {coPatrons.map((p) => patronText(p.name, p.party)).join(", ")}
            </dd>
          </>
        )}
        {bill.committee && (
          <>
            <dt className="font-medium text-slate-600">In committee</dt>
            <dd>
              {bill.committee.chamber} {bill.committee.name}
            </dd>
          </>
        )}
        {bill.next_hearing && (
          <>
            <dt className="font-medium text-slate-600">Next hearing</dt>
            <dd className="tabular-nums">
              {formatDate(bill.next_hearing.date)}, {bill.next_hearing.committee.chamber}{" "}
              {bill.next_hearing.committee.name}
            </dd>
          </>
        )}
        <dt className="font-medium text-slate-600">Latest action</dt>
        <dd className="tabular-nums">{formatDate(bill.updated_at)}</dd>
        <dt className="font-medium text-slate-600">Last updated</dt>
        <dd className="tabular-nums">{formatTimestamp(bill.generated_at_utc)}</dd>
      </dl>

      {(bill.summaries.latest ?? bill.summaries.introduced) && (
        <section aria-labelledby="summary-heading" className="space-y-2">
          <h2 id="summary-heading" className="text-lg font-semibold">
            Official summary
          </h2>
          <p className="max-w-prose whitespace-pre-line text-slate-800">
            {bill.summaries.latest ?? bill.summaries.introduced}
          </p>
          {bill.summaries.introduced && bill.summaries.introduced !== bill.summaries.latest && (
            <details className="max-w-prose text-slate-700">
              <summary className="cursor-pointer text-sm">Summary as introduced</summary>
              <p className="mt-2 whitespace-pre-line">{bill.summaries.introduced}</p>
            </details>
          )}
        </section>
      )}

      <p>
        <a className="font-medium underline" href={bill.lis_url}>
          Read {bill.bill_number} on the Legislative Information System
        </a>
      </p>
    </article>
  );
}
