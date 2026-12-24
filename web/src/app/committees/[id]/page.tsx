import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { BillRefList } from "@/components/BillRefList";
import type { CommitteeSeason } from "@/lib/contract";
import { getCommittee, getCommittees } from "@/lib/data";
import { chamberName, countdownText, formatDate, rateWithCount, sharePercent } from "@/lib/format";

export const dynamicParams = false;

export async function generateStaticParams() {
  const list = await getCommittees();
  return list.committees.map((c) => ({ id: c.id }));
}

export async function generateMetadata({ params }: PageProps<"/committees/[id]">): Promise<Metadata> {
  const { id } = await params;
  const c = await getCommittee(id);
  if (!c) return { title: "Committee not found" };
  const title = `${c.chamber} ${c.name}`;
  return {
    title,
    description: `How the ${chamberName(c.chamber)} ${c.name} committee handled its bills.`,
    alternates: { canonical: `/committees/${c.id}` },
  };
}

function Stat({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 p-3">
      <dt className="text-sm text-slate-600">{label}</dt>
      <dd className="num mt-1 text-xl font-semibold">{value}</dd>
      {detail && <dd className="num mt-0.5 text-sm text-slate-600">{detail}</dd>}
    </div>
  );
}

const length = (year: number) => (year % 2 === 1 ? "short" : "long");

function SeasonRow({ s }: { s: CommitteeSeason }) {
  return (
    <tr className="border-b border-slate-100 align-top">
      <th scope="row" className="py-2 pr-3 font-medium">
        {s.session_year} <span className="font-normal text-slate-600">({length(s.session_year)})</span>
      </th>
      <td className="whitespace-nowrap py-2 pr-3">{s.n_bills_referred}</td>
      <td className="whitespace-nowrap py-2 pr-3">{rateWithCount(s.kill_rate, s.n_killed, s.n_bills_referred)}</td>
      <td className="hidden whitespace-nowrap py-2 pr-3 sm:table-cell">
        {rateWithCount(s.no_vote_death_rate, s.n_no_vote_deaths, s.n_bills_referred)}
      </td>
      <td className="hidden whitespace-nowrap py-2 pr-3 md:table-cell">
        {rateWithCount(s.friction_rate, s.n_reported_amended, s.n_reported, "reports")}
      </td>
      <td className="hidden whitespace-nowrap py-2 pr-3 lg:table-cell">{s.median_days_to_first_action ?? "—"}</td>
    </tr>
  );
}

export default async function CommitteePage({ params }: PageProps<"/committees/[id]">) {
  const { id } = await params;
  const c = await getCommittee(id);
  if (!c) notFound();
  const s = c.comparison;
  return (
    <div className="space-y-8">
      <header className="space-y-1">
        <p className="text-sm">
          <Link href="/committees" className="underline underline-offset-2">
            Committees
          </Link>
        </p>
        <h1 className="text-2xl font-semibold tracking-tight">
          {c.chamber} {c.name}
        </h1>
        <p className="text-slate-700">
          {chamberName(c.chamber)} standing committee
          {c.is_money_committee &&
            ". A money committee: bills that cost the state money are sent here, and many end here"}
          .
        </p>
      </header>

      <section aria-labelledby="now-heading" className="space-y-3">
        <h2 id="now-heading" className="text-lg font-semibold">
          Now
        </h2>
        {c.now ? (
          <p className="num text-slate-800">
            {c.now.n_open_now === 1 ? "1 bill is" : `${c.now.n_open_now} bills are`} waiting in this committee.
            {c.now.next_deadline && c.now.days_to_next_deadline !== null && (
              <>
                {" "}
                Next deadline: {formatDate(c.now.next_deadline)} ({countdownText(c.now.days_to_next_deadline)},
                scheduled).
              </>
            )}
          </p>
        ) : (
          <p className="text-slate-700">No bills of this session have been sent to this committee yet.</p>
        )}
        <BillRefList bills={c.bills} empty="No open bills in this committee." />
      </section>

      {s && (
        <section aria-labelledby="last-heading" className="space-y-3">
          <h2 id="last-heading" className="text-lg font-semibold">
            In {s.session_year}, the last short session
          </h2>
          <dl className="grid grid-cols-2 gap-3 md:grid-cols-5">
            <Stat label="Bills referred" value={String(s.n_bills_referred)} />
            <Stat
              label="Stopped in committee"
              value={s.kill_rate === null ? "—" : sharePercent(s.kill_rate)}
              detail={`${s.n_killed} of ${s.n_bills_referred} bills`}
            />
            <Stat
              label="Died with no recorded vote"
              value={s.no_vote_death_rate === null ? "—" : sharePercent(s.no_vote_death_rate)}
              detail={`${s.n_no_vote_deaths} of ${s.n_bills_referred} bills`}
            />
            <Stat
              label="Amended when reported"
              value={s.friction_rate === null ? "—" : sharePercent(s.friction_rate)}
              detail={`${s.n_reported_amended} of ${s.n_reported} reported`}
            />
            <Stat
              label="Median days to first action"
              value={s.median_days_to_first_action === null ? "—" : String(s.median_days_to_first_action)}
              detail="referrals that were acted on"
            />
          </dl>
          <ul className="num list-disc space-y-1 pl-5 text-sm text-slate-700">
            {s.n_killed > 0 && (
              <li>
                Bills stopped after a subcommittee recommendation:{" "}
                {rateWithCount(s.subcommittee_kill_share, s.n_killed_in_subcommittee, s.n_killed)}.
              </li>
            )}
            <li>
              {s.party_line_vote_share !== null
                ? `Votes along party lines: ${sharePercent(s.party_line_vote_share)} of the ${s.n_votes_party_known} committee and subcommittee votes whose party split is known.`
                : "Party-line voting: no votes with a known party split this session."}
            </li>
          </ul>
        </section>
      )}

      {c.seasons.length > 0 && (
        <section aria-labelledby="history-heading" className="space-y-2">
          <h2 id="history-heading" className="text-lg font-semibold">
            Every session since {c.seasons[0].session_year}
          </h2>
          <p className="text-sm text-slate-700">
            Odd years are short sessions (46 days), even years long ones (60 days), so compare a year with others of the
            same length.
          </p>
          <div className="overflow-x-auto">
            <table className="num w-full border-collapse text-left text-sm">
              <caption className="sr-only">{c.name}: bills referred and their fate, by session.</caption>
              <thead className="border-b border-slate-300 text-xs uppercase tracking-wide text-slate-600">
                <tr>
                  <th scope="col" className="py-2 pr-3 font-medium">
                    Session
                  </th>
                  <th scope="col" className="py-2 pr-3 font-medium">
                    Bills
                  </th>
                  <th scope="col" className="py-2 pr-3 font-medium">
                    Stopped in committee
                  </th>
                  <th scope="col" className="hidden py-2 pr-3 font-medium sm:table-cell">
                    No recorded vote
                  </th>
                  <th scope="col" className="hidden py-2 pr-3 font-medium md:table-cell">
                    Amended when reported
                  </th>
                  <th scope="col" className="hidden py-2 pr-3 font-medium lg:table-cell">
                    Median days
                  </th>
                </tr>
              </thead>
              <tbody>
                {[...c.seasons].reverse().map((x) => (
                  <SeasonRow key={x.session_year} s={x} />
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
