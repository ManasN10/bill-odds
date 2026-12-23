// Who is behind the bill and where it stands in the process. Party is text (D, R, I), never a
// color. A co-patron from a different party than the chief patron is marked "other party",
// because cross-party support is a fact readers ask about; the wording is the same either way.
import type { BillDetail } from "@/lib/contract";
import { formatDate, patronText } from "@/lib/format";

const ROLE: Record<BillDetail["patrons"][number]["role"], string> = {
  chief_patron: "Chief patron",
  chief_co_patron: "Chief co-patron",
  co_patron: "Co-patron",
};

export function People({ bill }: { bill: BillDetail }) {
  const chief = bill.patrons.find((p) => p.role === "chief_patron");
  const others = bill.patrons.filter((p) => p.role !== "chief_patron");
  const chiefParty = chief?.party ?? bill.patron_party;
  const crossParty = others.filter((p) => p.party && chiefParty && p.party !== chiefParty).length;
  return (
    <section aria-labelledby="people-heading" className="space-y-3">
      <h2 id="people-heading" className="text-lg font-semibold">
        People and process
      </h2>
      <dl className="grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-[max-content_1fr]">
        <dt className="font-medium text-slate-600">Chief patron</dt>
        <dd>{patronText(bill.patron_name, bill.patron_party)}</dd>
        {others.length > 0 && (
          <>
            <dt className="font-medium text-slate-600">
              Co-patrons <span className="num font-normal">({others.length})</span>
            </dt>
            <dd>
              <ul className="flex flex-wrap gap-x-3 gap-y-1">
                {others.map((p) => (
                  <li key={`${p.role}-${p.name}`}>
                    {patronText(p.name, p.party)}
                    {p.role === "chief_co_patron" && <span className="text-sm text-slate-600"> · {ROLE[p.role].toLowerCase()}</span>}
                    {p.party && chiefParty && p.party !== chiefParty && (
                      <span className="ml-1 rounded bg-slate-100 px-1 text-xs text-slate-700 ring-1 ring-slate-200">other party</span>
                    )}
                  </li>
                ))}
              </ul>
              {crossParty > 0 && (
                <p className="mt-1 text-sm text-slate-600 num">
                  {crossParty} of {others.length} from a different party than the chief patron.
                </p>
              )}
            </dd>
          </>
        )}
        <dt className="font-medium text-slate-600">Stage</dt>
        <dd>{bill.stage_label}</dd>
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
            <dd>
              <span className="num">{formatDate(bill.next_hearing.date)}</span>, {bill.next_hearing.committee.chamber}{" "}
              {bill.next_hearing.committee.name}
            </dd>
          </>
        )}
        <dt className="font-medium text-slate-600">Latest action</dt>
        <dd className="num">{formatDate(bill.updated_at)}</dd>
      </dl>
      <p>
        <a className="font-medium underline" href={bill.lis_url}>
          Read {bill.bill_number} on the Legislative Information System
        </a>
      </p>
    </section>
  );
}
