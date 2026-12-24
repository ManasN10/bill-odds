import type { Metadata } from "next";
import { CommitteeScatter } from "@/components/committees/CommitteeScatter";
import { CommitteeTable } from "@/components/committees/CommitteeTable";
import { getCommittees } from "@/lib/data";

export const metadata: Metadata = {
  title: "Committees",
  description: "How each Virginia General Assembly committee handled the bills sent to it.",
  alternates: { canonical: "/committees" },
};

export default async function CommitteesPage() {
  const data = await getCommittees();
  const year = data.comparison_year;
  return (
    <div className="space-y-8">
      <header className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight">Committees</h1>
        <p className="max-w-3xl text-slate-700">
          Most bills that fail die in committee. These figures show how each committee handled the bills sent to it in{" "}
          {year}, the last short session like {data.session_year}. They describe what happened; they are not part of the
          forecast, which learns from all past sessions.
        </p>
      </header>

      <section aria-labelledby="where-heading" className="space-y-2">
        <h2 id="where-heading" className="text-lg font-semibold">
          Where bills stopped in {year}
        </h2>
        <p className="max-w-3xl text-sm text-slate-700">
          Each dot is a committee; a bigger dot had more bills. Further right, a larger share of them stopped in committee; higher
          up, more of those bills died without a recorded vote, for example by being left in committee at the deadline.
          The table below has the same numbers.
        </p>
        <CommitteeScatter
          committees={data.committees}
          label={`Scatter plot of ${data.committees.length} committees: share of bills stopped in committee against share that died with no recorded vote, ${year}.`}
        />
      </section>

      <section aria-labelledby="table-heading" className="space-y-2">
        <h2 id="table-heading" className="text-lg font-semibold">
          All committees
        </h2>
        <CommitteeTable data={data} />
        <dl className="grid max-w-3xl gap-x-6 gap-y-2 text-sm text-slate-700 sm:grid-cols-2">
          <div>
            <dt className="font-medium text-slate-900">Stopped in committee</dt>
            <dd>
              Bills whose last stop was this committee and that failed there, by a vote to pass by indefinitely or
              table, or by being left at the deadline. Withdrawn and incorporated bills are counted separately.
            </dd>
          </div>
          <div>
            <dt className="font-medium text-slate-900">No recorded vote</dt>
            <dd>Stopped in committee with no roll-call tally in the committee or its subcommittees. A voice vote is not recorded.</dd>
          </div>
          <div>
            <dt className="font-medium text-slate-900">Median days to first action</dt>
            <dd>
              Median days from referral (or day 1) to the first subcommittee or committee decision, over the referrals that were
              acted on.
            </dd>
          </div>
          <div>
            <dt className="font-medium text-slate-900">Amended when reported</dt>
            <dd>Bills the committee reported with amendments or a substitute, out of all the bills it reported.</dd>
          </div>
          <div>
            <dt className="font-medium text-slate-900">In committee now</dt>
            <dd>{data.session_year} bills waiting in the committee today.</dd>
          </div>
        </dl>
      </section>
    </div>
  );
}
