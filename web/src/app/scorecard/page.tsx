import type { Metadata } from "next";
import { TrackView } from "@/components/Tracked";
import Link from "next/link";
import { CHECKPOINT_LABEL, fixed, interval, pct1, signed } from "@/components/scorecard/format";
import { ScorecardExplorer } from "@/components/scorecard/ScorecardExplorer";
import { BACKTEST_OPTIMISM, PRE_D57_NOTE, SEEN_2026, WEAK_SPOTS } from "@/content/modelCard";
import { INTERVAL_SENTENCE } from "@/content/methodology";
import { getMeta, getScorecard } from "@/lib/data";
import { formatDate } from "@/lib/format";

export const metadata: Metadata = {
  title: "Scorecard",
  description: "How accurate the forecasts are: a one-time test on the 2026 session, seven backtest sessions, and the known weak spots.",
  alternates: { canonical: "/scorecard" },
};

// Subgroups of the 2026 test other than party: [group, table title, label when true, when false].
const SUBGROUPS = [
  ["is_senate_bill", "By chamber of origin", "Senate bills", "House bills"],
  ["patron_is_majority", "By the patron's place in the chamber", "Majority-party patron", "Minority-party patron"],
  ["is_prefiled", "By filing time", "Prefiled", "Filed during the session"],
  ["is_carryover", "By carryover", "Continued from the year before", "New this session"],
] as const;

function Badge({ children }: { children: React.ReactNode }) {
  return <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 align-middle text-xs font-medium text-slate-800 ring-1 ring-slate-300">{children}</span>;
}

export default async function ScorecardPage() {
  const [card, meta] = await Promise.all([getScorecard(), getMeta()]);
  const t = card.test;
  const range = `${card.backtest.folds_from}-${card.backtest.folds_to}`;
  const allBeat = t.checkpoints.every((c) => c.verdict === "beats B3");
  return (
    <div className="space-y-10">
      <TrackView event="scorecard_viewed" />
      <header className="space-y-3">
        <h1 className="text-2xl font-semibold tracking-tight">Scorecard</h1>
        <p className="max-w-3xl text-lg text-slate-800">
          Before any {meta.session_year} forecast, the model was tested once on the {t.session_year} session, which no model, baseline or
          tuning step had read. {allBeat ? "It beat the best simple baseline at all four checkpoints." : "Results by checkpoint are below."} This page
          also shows where it is weak.
        </p>
        <p className="max-w-3xl text-sm text-slate-700">
          The {meta.session_year} scorecard starts as bills are decided: an interim scorecard at crossover for the steps decided by
          then, and the final one after the governor&apos;s last actions, about 30 days after the reconvened session. Its rules were
          fixed before the session (below).
        </p>
      </header>

      <section aria-labelledby="test-heading" className="space-y-3">
        <h2 id="test-heading" className="text-lg font-semibold">
          The one-time test on {t.session_year}
          <Badge>Test, scored once</Badge>
        </h2>
        <p className="max-w-3xl text-sm text-slate-700">
          Trained on {t.train_years[0]}-{t.train_years[t.train_years.length - 1]}, then scored on every {t.session_year} bill still
          open at each checkpoint, on {formatDate(t.run_utc.slice(0, 10))} (code version <span className="pct">{t.commit}</span>). The
          rule for judging it was written before it ran: the model beats Baseline 3 at a checkpoint when the 95% intervals of both
          differences, in Brier score and in log loss, are below zero. Nothing was retuned afterwards.
        </p>
        <div className="overflow-x-auto">
          <table className="num w-full border-collapse text-left text-sm">
            <caption className="sr-only">The {t.session_year} test by checkpoint.</caption>
            <thead className="border-b border-slate-300 text-xs uppercase tracking-wide text-slate-600">
              <tr>
                <th scope="col" className="py-2 pr-3 font-medium">Checkpoint</th>
                <th scope="col" className="hidden py-2 pr-3 font-medium sm:table-cell">Bills</th>
                <th scope="col" className="py-2 pr-3 font-medium">Brier: model / B3</th>
                <th scope="col" className="hidden py-2 pr-3 font-medium lg:table-cell">Difference</th>
                <th scope="col" className="hidden py-2 pr-3 font-medium md:table-cell">Log loss: model / B3</th>
                <th scope="col" className="hidden py-2 pr-3 font-medium md:table-cell">AUC: model / B3</th>
                <th scope="col" className="py-2 pr-3 font-medium">Result</th>
              </tr>
            </thead>
            <tbody>
              {t.checkpoints.map((c) => (
                <tr key={c.checkpoint} className="border-b border-slate-100 align-top">
                  <th scope="row" className="py-2 pr-3 font-medium">
                    {CHECKPOINT_LABEL[c.checkpoint]}
                    <span className="block font-normal text-slate-600 sm:hidden">{c.n_bills.toLocaleString("en-US")} bills</span>
                  </th>
                  <td className="hidden py-2 pr-3 sm:table-cell">{c.n_bills.toLocaleString("en-US")}</td>
                  <td className="whitespace-nowrap py-2 pr-3">
                    {fixed(c.brier.value, 4)} / {fixed(c.brier_b3, 4)}
                  </td>
                  <td className="hidden whitespace-nowrap py-2 pr-3 lg:table-cell">{interval(c.brier_minus_b3.lo, c.brier_minus_b3.hi, 4)}</td>
                  <td className="hidden whitespace-nowrap py-2 pr-3 md:table-cell">
                    {fixed(c.log_loss, 4)} / {fixed(c.log_loss_b3, 4)}
                  </td>
                  <td className="hidden whitespace-nowrap py-2 pr-3 md:table-cell">
                    {fixed(c.auc, 3)} / {fixed(c.auc_b3, 3)}
                  </td>
                  <td className="py-2 pr-3">{c.verdict === "beats B3" ? "Beats B3" : c.verdict === "loses to B3" ? "Loses to B3" : "No clear difference"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="max-w-3xl rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950">
          <span className="font-semibold">Note.</span> {PRE_D57_NOTE}
        </p>
        <p className="max-w-3xl text-sm text-slate-700">{SEEN_2026}</p>
        <details className="max-w-3xl text-sm text-slate-700">
          <summary className="cursor-pointer font-medium text-slate-900">What these scores mean</summary>
          <dl className="mt-2 space-y-2">
            <div>
              <dt className="font-medium text-slate-900">Brier score</dt>
              <dd>The average squared gap between a forecast and what happened (1 if the bill became law, 0 if not). 0 is perfect; always saying 50% scores 0.25. Lower is better.</dd>
            </div>
            <div>
              <dt className="font-medium text-slate-900">Log loss</dt>
              <dd>Like the Brier score, but it punishes confident misses much harder. Lower is better.</dd>
            </div>
            <div>
              <dt className="font-medium text-slate-900">AUC</dt>
              <dd>The chance that a bill which became law had a higher forecast than one which did not. 0.5 is guessing, 1 is perfect ranking.</dd>
            </div>
            <div>
              <dt className="font-medium text-slate-900">Difference</dt>
              <dd>The model&apos;s Brier score minus Baseline 3&apos;s, as a 95% interval; entirely below zero means the model is better. {INTERVAL_SENTENCE}</dd>
            </div>
          </dl>
        </details>
      </section>

      <section aria-labelledby="explore-heading" className="space-y-3">
        <h2 id="explore-heading" className="sr-only">
          By checkpoint
        </h2>
        <p className="max-w-3xl rounded-lg border border-slate-200 p-3 text-sm text-slate-700">
          <span className="font-semibold text-slate-900">Backtest {range}.</span> {BACKTEST_OPTIMISM}
        </p>
        <ScorecardExplorer card={card} />
      </section>

      <section aria-labelledby="party-heading" className="space-y-3">
        <h2 id="party-heading" className="text-lg font-semibold">
          By the patron&apos;s party, {t.session_year} test
        </h2>
        <p className="max-w-3xl text-sm text-slate-700">
          The mean forecast minus the share that became law, for bills whose chief patron is in each party. Zero is right on average;
          a gap over 5 points would be flagged.
          {t.session_year === 2026 && " In 2026 the Democratic patrons were the majority party."}
        </p>
        <div className="overflow-x-auto">
          <table className="num w-full max-w-3xl border-collapse text-left text-sm">
            <caption className="sr-only">Calibration by patron party in the {t.session_year} test.</caption>
            <thead className="border-b border-slate-300 text-xs uppercase tracking-wide text-slate-600">
              <tr>
                <th scope="col" className="py-2 pr-3 font-medium">Checkpoint</th>
                <th scope="col" className="py-2 pr-3 font-medium">Party</th>
                <th scope="col" className="py-2 pr-3 font-medium">Bills</th>
                <th scope="col" className="hidden py-2 pr-3 font-medium sm:table-cell">Became law</th>
                <th scope="col" className="py-2 pr-3 font-medium">Gap: model / B3</th>
              </tr>
            </thead>
            <tbody>
              {t.party.map((p) => (
                <tr key={`${p.checkpoint}-${p.party}`} className="border-b border-slate-100">
                  <th scope="row" className="py-1.5 pr-3 font-normal">{CHECKPOINT_LABEL[p.checkpoint]}</th>
                  <td className="py-1.5 pr-3">{p.party}</td>
                  <td className="py-1.5 pr-3">{p.n_bills.toLocaleString("en-US")}</td>
                  <td className="hidden py-1.5 pr-3 sm:table-cell">{pct1(p.observed)}</td>
                  <td className="whitespace-nowrap py-1.5 pr-3">
                    {signed(p.gap * 100, 1)} / {signed(p.gap_b3 * 100, 1)} points
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section aria-labelledby="subgroups-heading" className="space-y-3">
        <h2 id="subgroups-heading" className="text-lg font-semibold">
          Other subgroups, {t.session_year} test
        </h2>
        <p className="max-w-3xl text-sm text-slate-700">
          The same check for other groups of bills: the mean forecast minus the share that became law. A gap over 5 points is
          flagged.
        </p>
        {SUBGROUPS.filter(([g]) => new Set(t.subgroups.filter((r) => r.group === g).map((r) => r.value)).size > 1).map(
          ([g, title, yes, no]) => (
            <div key={g} className="overflow-x-auto">
              <table className="num w-full max-w-3xl border-collapse text-left text-sm">
                <caption className="py-1 text-left text-sm font-medium text-slate-900">{title}</caption>
                <thead className="border-b border-slate-300 text-xs uppercase tracking-wide text-slate-600">
                  <tr>
                    <th scope="col" className="py-2 pr-3 font-medium">Checkpoint</th>
                    <th scope="col" className="py-2 pr-3 font-medium">Group</th>
                    <th scope="col" className="py-2 pr-3 font-medium">Bills</th>
                    <th scope="col" className="hidden py-2 pr-3 font-medium sm:table-cell">Forecast / became law</th>
                    <th scope="col" className="py-2 pr-3 font-medium">Gap</th>
                  </tr>
                </thead>
                <tbody>
                  {t.subgroups
                    .filter((r) => r.group === g)
                    .map((r) => (
                      <tr key={`${r.checkpoint}-${r.value}`} className="border-b border-slate-100">
                        <th scope="row" className="py-1.5 pr-3 font-normal">{CHECKPOINT_LABEL[r.checkpoint]}</th>
                        <td className="py-1.5 pr-3">{r.value ? yes : no}</td>
                        <td className="py-1.5 pr-3">{r.n_bills.toLocaleString("en-US")}</td>
                        <td className="hidden py-1.5 pr-3 sm:table-cell">
                          {pct1(r.mean_p)} / {pct1(r.observed)}
                        </td>
                        {/* The badge may wrap under the number, so the table fits a phone. */}
                        <td className="py-1.5 pr-3">
                          <span className="whitespace-nowrap">{signed(r.gap * 100, 1)} points</span>
                          {r.flag && <Badge>over 5 points</Badge>}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          ),
        )}
      </section>

      <section aria-labelledby="weak-heading" className="space-y-3">
        <h2 id="weak-heading" className="text-lg font-semibold">
          Known weak spots
        </h2>
        <ul className="max-w-3xl space-y-3">
          {WEAK_SPOTS.map((w) => (
            <li key={w.title} className="text-sm text-slate-700">
              <span className="block font-semibold text-slate-900">{w.title}</span>
              {w.text}
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="plan-heading" className="max-w-3xl space-y-2 text-sm text-slate-700">
        <h2 id="plan-heading" className="text-lg font-semibold text-slate-900">
          How {meta.session_year} will be graded, fixed in advance
        </h2>
        <ul className="list-disc space-y-1 pl-5">
          <li>Four checkpoints: each bill&apos;s first forecast, the day before the session, the eve of crossover and the eve of adjournment.</li>
          <li>Only bills still open at a checkpoint count, so a bill already decided never pads the score.</li>
          <li>
            Scores: Brier score with its decomposition, Brier skill against Baseline 3, log loss, AUC, expected calibration error and
            a reliability diagram with Wilson intervals, each with bootstrap intervals over companion bills.
          </li>
          <li>Also shown: whether a bill, or the bill it was incorporated into, became law, the result without incorporated bills, and carried-over bills.</li>
          <li>At crossover, an interim scorecard of the steps already decided (clearing the first committee, passing the first chamber), so early deaths do not skew it.</li>
          <li>The final scorecard after the governor&apos;s last actions. Any later change to the model ships as a new version, scored separately.</li>
        </ul>
        <p>
          How the model works: <Link href="/methodology" className="underline underline-offset-2">Methodology</Link>.
        </p>
      </section>
    </div>
  );
}
