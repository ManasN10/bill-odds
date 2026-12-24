"use client";
// One checkpoint at a time: its reliability diagram (2026 test or the pooled backtest), the
// model against the baselines on the backtest, and every backtest session. The selector is a
// set of radio buttons, so it works with a keyboard and says which checkpoint is shown.
import { useState } from "react";
import type { Checkpoint, Scorecard } from "@/lib/contract";
import { CHECKPOINT_LABEL, CHECKPOINT_TEXT, fixed, interval, MODEL_LABEL, pct1 } from "./format";
import { ReliabilityChart } from "./ReliabilityChart";

const CHECKPOINTS: Checkpoint[] = ["at_filing", "launch", "crossover_eve", "adjournment_eve"];
const MODELS = ["staged", "B3", "B2", "B1", "direct_lr"] as const;

function Choice<T extends string>({ name, legend, value, options, onChange }: { name: string; legend: string; value: T; options: [T, string][]; onChange: (v: T) => void }) {
  return (
    <fieldset className="min-w-0">
      <legend className="mb-1 text-sm font-medium">{legend}</legend>
      <div className="flex flex-wrap gap-2">
        {options.map(([v, label]) => (
          <label key={v} className={`cursor-pointer rounded border px-2.5 py-1 text-sm has-[:focus-visible]:outline has-[:focus-visible]:outline-2 ${v === value ? "border-slate-800 bg-slate-800 text-white" : "border-slate-300 hover:bg-slate-50"}`}>
            <input type="radio" name={name} value={v} checked={v === value} onChange={() => onChange(v)} className="sr-only" />
            {label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

export function ScorecardExplorer({ card }: { card: Scorecard }) {
  const [cp, setCp] = useState<Checkpoint>("crossover_eve");
  const [source, setSource] = useState<"test" | "backtest">("test");
  const bt = card.backtest;
  const range = `${bt.folds_from}-${bt.folds_to}`;
  const bins =
    source === "test"
      ? card.test.checkpoints.find((c) => c.checkpoint === cp)!.reliability
      : bt.reliability.filter((b) => b.checkpoint === cp);
  const sourceLabel = source === "test" ? `${card.test.session_year} test` : `backtest ${range}, sessions pooled`;
  const outside = (b: (typeof bins)[number]) => b.mean_p < b.wilson_lo || b.mean_p > b.wilson_hi;
  const mean = MODELS.map((m) => bt.mean.find((r) => r.checkpoint === cp && r.model === m)!);
  const diff = bt.b3_differences.find((d) => d.checkpoint === cp)!;
  const folds = bt.folds.filter((f) => f.checkpoint === cp);

  return (
    <div className="space-y-8">
      <div className="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-4">
        <Choice name="checkpoint" legend="Checkpoint" value={cp} options={CHECKPOINTS.map((c) => [c, CHECKPOINT_LABEL[c]])} onChange={setCp} />
        <p className="text-sm text-slate-700">
          {CHECKPOINT_LABEL[cp]}: {CHECKPOINT_TEXT[cp]}. Only bills still open then are scored.
        </p>
      </div>

      <section aria-labelledby="reliability-heading" className="space-y-3">
        <h2 id="reliability-heading" className="text-lg font-semibold">
          Do the chances mean what they say?
        </h2>
        <p className="max-w-3xl text-sm text-slate-700">
          Bills are grouped by their forecast. If the model is well calibrated, about 30% of bills forecast near 30% become law, and
          the dots sit on the dashed diagonal. The bar on each dot is the 95% interval for the share that became law; a dot whose
          bar misses the diagonal is off by more than chance explains.
        </p>
        <Choice
          name="source"
          legend="Bills"
          value={source}
          options={[
            ["test", `${card.test.session_year} test`],
            ["backtest", `Backtest ${range}`],
          ]}
          onChange={setSource}
        />
        <div className="grid gap-6 md:grid-cols-[minmax(0,440px)_1fr]">
          <ReliabilityChart bins={bins} label={`Reliability diagram, ${CHECKPOINT_LABEL[cp]}, ${sourceLabel}: mean forecast against the share that became law, by forecast band.`} />
          <div className="overflow-x-auto">
            <table className="num w-full border-collapse text-left text-sm">
              <caption className="mb-1 text-left text-sm text-slate-600">
                {CHECKPOINT_LABEL[cp]}, {sourceLabel}
              </caption>
              <thead className="border-b border-slate-300 text-xs uppercase tracking-wide text-slate-600">
                <tr>
                  <th scope="col" className="py-1.5 pr-3 font-medium">Forecast band</th>
                  <th scope="col" className="py-1.5 pr-3 font-medium">Bills</th>
                  <th scope="col" className="py-1.5 pr-3 font-medium">Mean forecast</th>
                  <th scope="col" className="py-1.5 pr-3 font-medium">Became law</th>
                  <th scope="col" className="hidden py-1.5 pr-3 font-medium sm:table-cell">95% interval</th>
                </tr>
              </thead>
              <tbody>
                {bins.map((b) => (
                  <tr key={b.lo} className="border-b border-slate-100">
                    <th scope="row" className="whitespace-nowrap py-1.5 pr-3 font-normal">
                      {Math.round(b.lo * 100)}-{Math.round(b.hi * 100)}%
                    </th>
                    <td className="py-1.5 pr-3">{b.n.toLocaleString("en-US")}</td>
                    <td className="py-1.5 pr-3">{pct1(b.mean_p)}</td>
                    <td className="py-1.5 pr-3">
                      {pct1(b.observed)}
                      {outside(b) && <span className="ml-1 rounded bg-amber-50 px-1 text-xs font-medium text-amber-900 ring-1 ring-amber-200">off</span>}
                    </td>
                    <td className="hidden whitespace-nowrap py-1.5 pr-3 sm:table-cell">
                      {pct1(b.wilson_lo)}-{pct1(b.wilson_hi)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-xs text-slate-600">&ldquo;off&rdquo;: the mean forecast is outside the 95% interval of the share that became law.</p>
          </div>
        </div>
      </section>

      <section aria-labelledby="baselines-heading" className="space-y-3">
        <h2 id="baselines-heading" className="text-lg font-semibold">
          Against simple baselines, backtest {range}
        </h2>
        <p className="max-w-3xl text-sm text-slate-700">
          Mean over the seven backtest sessions, each forecast by a model trained only on earlier sessions. The baselines are simple
          rules the model must beat: the overall share of bills that became law (B1), that share by the bill&apos;s stage (B2), and by
          stage and the patron&apos;s political position (B3, the reference). Lower Brier score and log loss are better; higher AUC is
          better.
        </p>
        <div className="overflow-x-auto">
          <table className="num w-full border-collapse text-left text-sm">
            <caption className="sr-only">Backtest scores at {CHECKPOINT_LABEL[cp]}, with 95% intervals.</caption>
            <thead className="border-b border-slate-300 text-xs uppercase tracking-wide text-slate-600">
              <tr>
                <th scope="col" className="py-1.5 pr-3 font-medium">Model</th>
                <th scope="col" className="py-1.5 pr-3 font-medium">Brier</th>
                <th scope="col" className="hidden py-1.5 pr-3 font-medium md:table-cell">Log loss</th>
                <th scope="col" className="hidden py-1.5 pr-3 font-medium sm:table-cell">AUC</th>
              </tr>
            </thead>
            <tbody>
              {mean.map((m) => (
                <tr key={m.model} className={`border-b border-slate-100 ${m.model === "staged" ? "font-semibold" : ""}`}>
                  <th scope="row" className="py-1.5 pr-3 font-[inherit]">{MODEL_LABEL[m.model]}</th>
                  <td className="whitespace-nowrap py-1.5 pr-3">
                    {fixed(m.brier.value, 4)} <span className="font-normal text-slate-600">{interval(m.brier.lo, m.brier.hi, 4)}</span>
                  </td>
                  <td className="hidden whitespace-nowrap py-1.5 pr-3 md:table-cell">
                    {fixed(m.log_loss.value, 4)} <span className="font-normal text-slate-600">{interval(m.log_loss.lo, m.log_loss.hi, 4)}</span>
                  </td>
                  <td className="hidden whitespace-nowrap py-1.5 pr-3 sm:table-cell">{fixed(m.auc.value, 3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="num max-w-3xl text-sm text-slate-700">
          This model minus B3: Brier {fixed(diff.brier.value, 4)} {interval(diff.brier.lo, diff.brier.hi, 4)}, log loss{" "}
          {fixed(diff.log_loss.value, 4)} {interval(diff.log_loss.lo, diff.log_loss.hi, 4)} (negative is better), over {mean[0].n_bills.toLocaleString("en-US")} bills.
        </p>
      </section>

      <section aria-labelledby="folds-heading" className="space-y-3">
        <h2 id="folds-heading" className="text-lg font-semibold">
          Session by session
        </h2>
        <p className="max-w-3xl text-sm text-slate-700">
          The average hides the sessions where the model lost. Sessions up to 2022 are graded on outcomes from LegiScan, later ones on
          outcomes from the Legislative Information System.
        </p>
        <div className="overflow-x-auto">
          <table className="num w-full max-w-2xl border-collapse text-left text-sm">
            <caption className="sr-only">Brier score by backtest session at {CHECKPOINT_LABEL[cp]}.</caption>
            <thead className="border-b border-slate-300 text-xs uppercase tracking-wide text-slate-600">
              <tr>
                <th scope="col" className="py-1.5 pr-3 font-medium">Session</th>
                <th scope="col" className="py-1.5 pr-3 font-medium">Bills</th>
                <th scope="col" className="py-1.5 pr-3 font-medium">Brier, model</th>
                <th scope="col" className="py-1.5 pr-3 font-medium">Brier, B3</th>
                <th scope="col" className="py-1.5 pr-3 font-medium">Better</th>
              </tr>
            </thead>
            <tbody>
              {folds.map((f) => (
                <tr key={f.fold} className="border-b border-slate-100">
                  <th scope="row" className="whitespace-nowrap py-1.5 pr-3 font-normal">
                    {f.fold} <span className="text-slate-600">({f.labels})</span>
                  </th>
                  <td className="py-1.5 pr-3">{f.n_bills.toLocaleString("en-US")}</td>
                  <td className="py-1.5 pr-3">{fixed(f.brier, 4)}</td>
                  <td className="py-1.5 pr-3">{fixed(f.brier_b3, 4)}</td>
                  <td className="py-1.5 pr-3">{f.brier < f.brier_b3 ? "model" : <span className="font-semibold">B3</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
