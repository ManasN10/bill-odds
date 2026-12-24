// A short list of bills with their chance or outcome, for committee and member pages. Long lists
// show the first few and fold the rest into a native <details>, so the page works without JS.
import Link from "next/link";
import type { CommitteeDetail } from "@/lib/contract";
import { formatPercent, STATUS_LABEL } from "@/lib/format";

type Ref = CommitteeDetail["bills"][number];

function Row({ b }: { b: Ref }) {
  return (
    <li className="flex items-baseline justify-between gap-3 border-b border-slate-100 py-2 text-sm">
      <span>
        <Link href={`/bill/${b.bill_number}`} className="font-semibold underline-offset-2 hover:underline">
          {b.bill_number}
        </Link>{" "}
        <span className="text-slate-800">{b.title_short}</span>
      </span>
      {b.p_law !== null ? (
        <span className="pct shrink-0 font-semibold" aria-label={`${formatPercent(b.p_law)} chance of becoming law`}>
          {formatPercent(b.p_law)}
        </span>
      ) : (
        <span className="shrink-0 text-slate-700">{STATUS_LABEL[b.status]}</span>
      )}
    </li>
  );
}

export function BillRefList({ bills, shown = 10, empty }: { bills: Ref[]; shown?: number; empty: string }) {
  if (bills.length === 0) return <p className="text-sm text-slate-600">{empty}</p>;
  const rest = bills.slice(shown);
  return (
    <>
      <ul>
        {bills.slice(0, shown).map((b) => (
          <Row key={b.bill_number} b={b} />
        ))}
      </ul>
      {rest.length > 0 && (
        <details className="group mt-2">
          <summary className="cursor-pointer text-sm font-medium underline-offset-2 hover:underline">
            <span className="group-open:hidden">Show all {bills.length}</span>
            <span className="hidden group-open:inline">Show fewer</span>
          </summary>
          <ul>
            {rest.map((b) => (
              <Row key={b.bill_number} b={b} />
            ))}
          </ul>
        </details>
      )}
    </>
  );
}
