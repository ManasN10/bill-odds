// Who is behind the bill and where it stands in the process. Party is text (D, R, I), never a
// color. A co-patron from a different party than the chief patron is marked "other party",
// because cross-party support is a fact readers ask about; the wording is the same either way.
import Link from "next/link";
import type { BillDetail } from "@/lib/contract";
import { formatDate, patronText, sharePercent } from "@/lib/format";
import { awaitingReferral, REFERRAL_PENDING_TEXT } from "@/lib/referral";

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
        {awaitingReferral(bill) && (
          <>
            <dt className="font-medium text-slate-600">Committee</dt>
            <dd data-testid="referral-pending">{REFERRAL_PENDING_TEXT}</dd>
          </>
        )}
        {bill.committee && (
          <>
            <dt className="font-medium text-slate-600">In committee</dt>
            <dd>
              {bill.committee.chamber} {bill.committee.name}
              {bill.committee_record && <CommitteeRecord record={bill.committee_record} />}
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
        {bill.companions.length > 0 && (
          <>
            <dt className="font-medium text-slate-600">{bill.companions.length === 1 ? "Companion bill" : "Companion bills"}</dt>
            <dd>
              <BillLinks numbers={bill.companions} />
              <p className="text-sm text-slate-600">Identical or companion bills usually share a fate.</p>
            </dd>
          </>
        )}
        {bill.outcome?.incorporated_into && (
          <>
            <dt className="font-medium text-slate-600">Merged into</dt>
            <dd>
              <BillLinks numbers={[bill.outcome.incorporated_into]} />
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

function BillLinks({ numbers }: { numbers: string[] }) {
  return (
    <ul className="flex flex-wrap gap-x-3">
      {numbers.map((n) => (
        <li key={n}>
          <Link className="font-medium underline" href={`/bill/${n}`}>
            {n}
          </Link>
        </li>
      ))}
    </ul>
  );
}

// The committee's record in the last session of the same length (mart_committee_bi).
function CommitteeRecord({ record }: { record: NonNullable<BillDetail["committee_record"]> }) {
  // A past rate, not a forecast: sharePercent, as on the committee pages (the forecast formatter clamps
  // to "<1%", which is for open-bill probabilities only).
  const pct = sharePercent;
  return (
    <p className="mt-1 text-sm text-slate-600 num">
      In {record.session_year}, {pct(record.kill_rate)} of the {record.n_bills_referred} bills sent to this committee stopped
      there ({pct(record.no_vote_death_rate)} with no recorded vote).
    </p>
  );
}
