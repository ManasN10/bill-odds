import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { BillRefList } from "@/components/BillRefList";
import type { MemberSeason } from "@/lib/contract";
import { getLegislator, getLegislators } from "@/lib/data";
import { chamberName, formatChange, rateWithCount, sharePercent } from "@/lib/format";

export const dynamicParams = false;

export async function generateStaticParams() {
  const list = await getLegislators();
  return list.members.map((m) => ({ id: m.id }));
}

export async function generateMetadata({ params }: PageProps<"/legislators/[id]">): Promise<Metadata> {
  const { id } = await params;
  const m = await getLegislator(id);
  if (!m) return { title: "Member not found" };
  return {
    title: m.name,
    description: `Bills filed by ${m.name} and what happened to them.`,
    alternates: { canonical: `/legislators/${m.id}` },
  };
}

const MILESTONES = [
  { k: 1, label: "Cleared the first committee" },
  { k: 2, label: "Passed the chamber of origin" },
  { k: 3, label: "Passed both chambers" },
  { k: 4, label: "Became law" },
] as const;

function milestone(s: MemberSeason, k: 1 | 2 | 3 | 4) {
  return {
    n: s[`n_m${k}`],
    rate: s[`rate_m${k}`],
    median: s[`chamber_median_rate_m${k}`],
    party: s[`party_median_rate_m${k}`],
    vs: s[`rate_m${k}_vs_chamber`],
  };
}

function Funnel({ s, min }: { s: MemberSeason; min: number }) {
  const compare = s.n_bills >= min;
  return (
    <div className="space-y-2">
      <table className="num w-full max-w-2xl border-collapse text-left text-sm">
        <caption className="sr-only">
          What happened to the {s.n_bills} bills filed in {s.session_year}, beside the chamber median and the median member
          of the same party in the chamber.
        </caption>
        <thead className="border-b border-slate-300 text-xs uppercase tracking-wide text-slate-600">
          <tr>
            <th scope="col" className="py-2 pr-3 font-medium">
              Stage reached
            </th>
            <th scope="col" className="py-2 pr-3 font-medium">
              This member
            </th>
            <th scope="col" className="py-2 pr-3 font-medium">
              Chamber median
            </th>
            {s.party && (
              <th scope="col" className="py-2 pr-3 font-medium">
                {s.party} median
              </th>
            )}
            {compare && (
              <th scope="col" className="hidden py-2 pr-3 font-medium sm:table-cell">
                Vs. chamber
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {MILESTONES.map(({ k, label }) => {
            const m = milestone(s, k);
            return (
              <tr key={k} className="border-b border-slate-100">
                <th scope="row" className="py-2 pr-3 font-normal">
                  {label}
                </th>
                <td className="whitespace-nowrap py-2 pr-3">{rateWithCount(m.rate, m.n, s.n_bills)}</td>
                <td className="whitespace-nowrap py-2 pr-3">{m.median === null ? "—" : sharePercent(m.median)}</td>
                {s.party && (
                  <td className="whitespace-nowrap py-2 pr-3">{m.party === null ? "—" : sharePercent(m.party)}</td>
                )}
                {compare && (
                  <td className="hidden whitespace-nowrap py-2 pr-3 sm:table-cell">{m.vs === null ? "—" : formatChange(m.vs)}</td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="text-sm text-slate-700">
        Bills from the majority party usually pass more often, so these rates are not a measure of skill.
        {s.party && s.n_party_members_with_bills !== null && (
          <>
            {" "}
            The {s.party} median is the middle {s.party} member of the {s.chamber} that session, out of{" "}
            {s.n_party_members_with_bills} who filed at least one bill.
          </>
        )}
      </p>
      {!compare && (
        <p className="text-sm text-slate-700">
          With {s.n_bills} {s.n_bills === 1 ? "bill" : "bills"} that session, fewer than {min}, the rates are shown but
          not compared or ranked.
        </p>
      )}
    </div>
  );
}

export default async function MemberPage({ params }: PageProps<"/legislators/[id]">) {
  const { id } = await params;
  const [m, list] = await Promise.all([getLegislator(id), getLegislators()]);
  if (!m) notFound();
  const min = list.min_bills_to_rank;
  const s = m.comparison;
  return (
    <div className="space-y-8">
      <header className="space-y-1">
        <p className="text-sm">
          <Link href="/legislators" className="underline underline-offset-2">
            Legislators
          </Link>
        </p>
        <h1 className="text-2xl font-semibold tracking-tight">{m.name}</h1>
        <p className="text-slate-700">
          {chamberName(m.chamber)}
          {m.district && `, ${m.district}`}
          {m.party && ` · Party: ${m.party}`}
        </p>
      </header>

      <section aria-labelledby="now-heading" className="space-y-2">
        <h2 id="now-heading" className="text-lg font-semibold">
          Bills this session
        </h2>
        <p className="num text-sm text-slate-700">
          {m.bills.length === 0
            ? `No ${list.session_year} bills filed as chief patron yet.`
            : `${m.bills.length} ${m.bills.length === 1 ? "bill" : "bills"} as chief patron, most likely to become law first. Bills continued from ${list.session_year - 1} are included.`}
        </p>
        <BillRefList bills={m.bills} empty="" />
      </section>

      {s ? (
        <section aria-labelledby="last-heading" className="space-y-3">
          <h2 id="last-heading" className="text-lg font-semibold">
            In {s.session_year}: {s.n_bills} {s.n_bills === 1 ? "bill" : "bills"} filed
          </h2>
          {s.n_bills > 0 ? (
            <>
              <Funnel s={s} min={min} />
              <ul className="num list-disc space-y-1 pl-5 text-sm text-slate-700">
                <li>
                  Bills with a co-patron from another party:{" "}
                  {rateWithCount(s.bipartisan_copatron_index, s.n_bills_bipartisan, s.n_bills)}.
                </li>
                {s.les_score !== null && (
                  <li>
                    Effectiveness score: <span className="font-semibold">{s.les_score.toFixed(2)}</span> (the{" "}
                    {s.chamber} average is 1.00).
                  </li>
                )}
              </ul>
            </>
          ) : (
            <p className="text-sm text-slate-700">This member filed no bills as chief patron that session.</p>
          )}
        </section>
      ) : (
        <p className="text-slate-700">Not in office in {list.comparison_year}.</p>
      )}

      {m.seasons.length > 0 && (
        <section aria-labelledby="history-heading" className="space-y-2">
          <h2 id="history-heading" className="text-lg font-semibold">
            Every session since {m.seasons[0].session_year}
          </h2>
          <div className="overflow-x-auto">
            <table className="num w-full border-collapse text-left text-sm">
              <caption className="sr-only">{m.name}: bills filed and what happened to them, by session.</caption>
              <thead className="border-b border-slate-300 text-xs uppercase tracking-wide text-slate-600">
                <tr>
                  <th scope="col" className="py-2 pr-3 font-medium">
                    Session
                  </th>
                  <th scope="col" className="py-2 pr-3 font-medium">
                    Bills
                  </th>
                  <th scope="col" className="py-2 pr-3 font-medium">
                    Became law
                  </th>
                  <th scope="col" className="hidden py-2 pr-3 font-medium sm:table-cell">
                    Chamber median
                  </th>
                  <th scope="col" className="hidden py-2 pr-3 font-medium sm:table-cell">
                    Party median
                  </th>
                  <th scope="col" className="hidden py-2 pr-3 font-medium md:table-cell">
                    Effectiveness
                  </th>
                </tr>
              </thead>
              <tbody>
                {[...m.seasons].reverse().map((x) => (
                  <tr key={x.session_year} className="border-b border-slate-100">
                    <th scope="row" className="py-2 pr-3 font-medium">
                      {x.session_year} <span className="font-normal text-slate-600">({x.chamber})</span>
                    </th>
                    <td className="whitespace-nowrap py-2 pr-3">{x.n_bills}</td>
                    <td className="whitespace-nowrap py-2 pr-3">{rateWithCount(x.rate_m4, x.n_m4, x.n_bills)}</td>
                    <td className="hidden whitespace-nowrap py-2 pr-3 sm:table-cell">
                      {x.chamber_median_rate_m4 === null ? "—" : sharePercent(x.chamber_median_rate_m4)}
                    </td>
                    <td className="hidden whitespace-nowrap py-2 pr-3 sm:table-cell">
                      {x.party_median_rate_m4 === null || !x.party ? "—" : `${sharePercent(x.party_median_rate_m4)} (${x.party})`}
                    </td>
                    <td className="hidden whitespace-nowrap py-2 pr-3 md:table-cell">
                      {x.les_score === null ? "—" : x.les_score.toFixed(2)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section aria-labelledby="def-heading" className="max-w-3xl space-y-2 text-sm text-slate-700">
        <h2 id="def-heading" className="text-base font-semibold text-slate-900">
          How these are counted
        </h2>
        <p>
          A bill counts for the member who filed it as chief patron, in the session it was filed. Bills continued from
          an earlier year count in that year. The stages are those on bill pages: cleared the first committee, passed
          the chamber where it started, passed both chambers in the same text (a bill whose two versions died in conference
          does not count), and became law (a chapter in the Acts of Assembly).
        </p>
        <p>
          The effectiveness score is a simplified version of the Legislative Effectiveness Score of Craig Volden and
          Alan Wiseman. For each of five stages (filed, cleared committee, passed the chamber, passed both, became law)
          it takes the member&apos;s share of all the chamber&apos;s bills at that stage, adds the five shares, and
          scales the result so the chamber average is 1.00. A bill first sent to a money committee counts twice, as a
          stand-in for a more substantial bill. A score of 1.50 is half again the chamber average. It counts how far bills got, not what they do or how much they matter.
        </p>
        <p>
          Not shown: committee chairs and leadership roles, which no data source used here names, and individual voting
          records, which are not summarized yet.
        </p>
      </section>
    </div>
  );
}
