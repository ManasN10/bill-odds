// The official LIS summary, as written by the Division of Legislative Services, and the slot
// where the AI-written plain-English summary will go (Phase 6A). The slot renders nothing until
// that feature ships; when it does, the summary is labeled as AI-generated.
import type { BillDetail } from "@/lib/contract";

export function AiSummarySlot() {
  return null;
}

export function Summaries({ bill }: { bill: BillDetail }) {
  const latest = bill.summaries.latest ?? bill.summaries.introduced;
  return (
    <section aria-labelledby="summary-heading" className="space-y-2">
      <h2 id="summary-heading" className="text-lg font-semibold">
        What the bill does
      </h2>
      <AiSummarySlot />
      {latest ? (
        <>
          <p className="text-sm font-medium text-slate-600">Official summary</p>
          <p className="max-w-prose whitespace-pre-line text-slate-800">{latest}</p>
          {bill.summaries.introduced && bill.summaries.introduced !== bill.summaries.latest && (
            <details className="max-w-prose text-slate-700">
              <summary className="cursor-pointer text-sm">Summary as introduced</summary>
              <p className="mt-2 whitespace-pre-line">{bill.summaries.introduced}</p>
            </details>
          )}
        </>
      ) : (
        <p className="max-w-prose text-slate-700">
          No official summary has been published yet. The full title: {bill.title_full}
        </p>
      )}
    </section>
  );
}
