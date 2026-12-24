import type { Metadata } from "next";
import Link from "next/link";
import { getMeta, getStatus } from "@/lib/data";

export const metadata: Metadata = {
  title: "About",
  description: "What Bill Odds is, who makes it, and where its data comes from.",
  alternates: { canonical: "/about" },
};

export default async function AboutPage() {
  const [meta, status] = await Promise.all([getMeta(), getStatus()]);
  const lag = status.pipeline_lag;
  return (
    <div className="max-w-3xl space-y-6 text-slate-800">
      <h1 className="text-2xl font-semibold tracking-tight">About</h1>
      <p className="text-lg">
        {meta.site.name} gives every House and Senate bill of Virginia&apos;s {meta.session_year} General Assembly session a chance of
        becoming law, explains each forecast in plain English, and grades its own accuracy in public.
      </p>
      <section aria-labelledby="who-heading" className="space-y-2">
        <h2 id="who-heading" className="text-lg font-semibold">
          Who makes it
        </h2>
        <p>
          {meta.site.name} is an independent, nonpartisan project by {meta.site.owner_name}. It is not affiliated with the General
          Assembly, the Division of Legislative Automated Systems, any party, campaign or advocacy group, and it takes no position on
          any bill. It is free and carries no advertising.
        </p>
      </section>
      <section aria-labelledby="for-heading" className="space-y-2">
        <h2 id="for-heading" className="text-lg font-semibold">
          Who it is for
        </h2>
        <p>
          Advocates, reporters, lobbyists and legislative staff, students and residents who want to know which bills are likely to
          move. A forecast is a statistical estimate from public records, not a prediction of any one vote and not advice for a
          decision with legal or financial stakes.
        </p>
      </section>
      <section aria-labelledby="how-heading" className="space-y-2">
        <h2 id="how-heading" className="text-lg font-semibold">
          How to check it
        </h2>
        <ul className="list-disc space-y-1 pl-5">
          <li>
            <Link href="/methodology" className="underline underline-offset-2">
              Methodology
            </Link>
            : how the forecasts are made.
          </li>
          <li>
            <Link href="/scorecard" className="underline underline-offset-2">
              Scorecard
            </Link>
            : how accurate they have been, including where they fall short.
          </li>
          <li>
            <Link href="/download" className="underline underline-offset-2">
              Download
            </Link>
            : every forecast as a file.
          </li>
        </ul>
        <p>Published forecasts are kept as they were and never edited afterwards, so the scorecard grades what readers actually saw.</p>
      </section>
      <section aria-labelledby="data-heading" className="space-y-2">
        <h2 id="data-heading" className="text-lg font-semibold">
          Data and credit
        </h2>
        <p>
          {meta.attribution} Source:{" "}
          <a href={meta.source_url} className="underline underline-offset-2">
            LIS data files
          </a>
          . History before 2023: LegiScan (CC BY 4.0).
        </p>
        <p>
          {lag
            ? `Over the last ${lag.window_days} days, new state data reached this site a median of ${Math.round(lag.median_minutes)} minutes after the state published it (95th percentile ${Math.round(lag.p95_minutes)} minutes, longest ${Math.round(lag.max_minutes)}, over ${lag.n_deploys} updates). The goal is ${lag.target_minutes} minutes or less.`
            : "The delay between a state data update and this site is measured once the hourly updates run."}
        </p>
      </section>
      <section aria-labelledby="contact-heading" className="space-y-2">
        <h2 id="contact-heading" className="text-lg font-semibold">
          Contact
        </h2>
        <p>
          Corrections and questions:{" "}
          <a href={`mailto:${meta.site.contact_email}`} className="underline underline-offset-2">
            {meta.site.contact_email}
          </a>
          . Each bill page also has a &ldquo;Report a data issue&rdquo; link.
        </p>
      </section>
    </div>
  );
}
