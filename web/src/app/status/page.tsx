import type { Metadata } from "next";
import Link from "next/link";
import { UpdatedAgo } from "@/components/Freshness";
import { getMeta, getStatus } from "@/lib/data";
import { formatDate, formatTimestamp } from "@/lib/format";

export const metadata: Metadata = {
  title: "Pipeline status",
  description: "When the forecasts were last updated, how fresh each state data file is, and how long updates take.",
  alternates: { canonical: "/status" },
};

// Every number here is copied from status.json, which the run that built this deployment wrote
// (model/publish.py). Nothing is estimated; what has not been measured yet says so.
const RESPONSE: Record<number, string> = {
  200: "new version",
  304: "unchanged",
  404: "not published yet",
};

// The stage names pipeline/stages.py and the workflow write, in plain words.
const STAGE_NAMES: Record<string, string> = {
  restore: "Restore the data archive",
  bronze: "Load past sessions",
  ingest: "Fetch the state files",
  archive: "Save new file versions",
  gate: "Decide whether to deploy",
  warehouse: "Build the warehouse",
  "model-check": "Check the frozen model",
  "audit-log": "Read the audit log",
  "as-of build": "Rebuild as of the forecast day",
  scoring: "Score the bills",
};

function seconds(s: number): string {
  return s < 120 ? `${s.toFixed(0)} s` : `${(s / 60).toFixed(1)} min`;
}

function minutes(m: number): string {
  if (m < 60) return `${Math.round(m)} min`;
  const h = m / 60;
  return h < 48 ? `${h.toFixed(1)} h` : `${(h / 24).toFixed(1)} days`;
}

export default async function StatusPage() {
  const [status, meta] = await Promise.all([getStatus(), getMeta()]);
  const lag = status.pipeline_lag;
  const checked = status.lis_files.map((f) => f.last_checked_utc).sort();
  return (
    <div className="max-w-3xl space-y-8 text-slate-800">
      <header className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight">Pipeline status</h1>
        <p className="text-lg">
          The forecasts are rebuilt from the state&rsquo;s Legislative Information System (LIS) data files.{" "}
          <UpdatedAgo generatedAtUtc={status.generated_at_utc} staleAfterMinutes={status.stale_after_minutes} />.
        </p>
      </header>

      {meta.preview && (
        <section aria-labelledby="empty-heading" className="space-y-2 rounded-lg border border-amber-300 bg-amber-50 p-4 text-amber-950">
          <h2 id="empty-heading" className="text-lg font-semibold">
            No live run has published yet
          </h2>
          <p>
            This is a preview, built from a local run on data as of <span className="num">{formatDate(meta.preview.as_of)}</span>. The
            numbers below are that run&rsquo;s. The scheduled pipeline starts publishing before the session opens, and from then on
            this page shows each published run.
          </p>
        </section>
      )}

      <section aria-labelledby="run-heading" className="space-y-3">
        <h2 id="run-heading" className="text-lg font-semibold">
          {meta.preview ? "The run behind this page" : "Latest published run"}
        </h2>
        <dl className="num grid grid-cols-[auto_1fr] gap-x-6 gap-y-1">
          <dt className="text-slate-600">Published</dt>
          <dd>{formatTimestamp(status.generated_at_utc)}</dd>
          <dt className="text-slate-600">Data through</dt>
          <dd>{formatDate(status.data_through_date)}</dd>
          <dt className="text-slate-600">Run time</dt>
          <dd>{status.run_seconds > 0 ? `${status.run_seconds.toFixed(0)} seconds` : "not recorded for this run"}</dd>
          <dt className="text-slate-600">Model</dt>
          <dd>{meta.model_version}</dd>
          <dt className="text-slate-600">Shown as out of date after</dt>
          <dd>{minutes(status.stale_after_minutes)} without an update</dd>
        </dl>
      </section>

      <section aria-labelledby="lag-heading" className="space-y-3">
        <h2 id="lag-heading" className="text-lg font-semibold">
          Update delay, last {lag ? lag.window_days : 7} days
        </h2>
        {lag ? (
          <>
            <p>
              Minutes from a new state file to the updated forecasts going live, over {lag.n_deploys.toLocaleString("en-US")}{" "}
              {lag.n_deploys === 1 ? "deploy" : "deploys"}.
            </p>
            <table className="num w-full max-w-md text-left">
              <caption className="sr-only">Update delay in minutes</caption>
              <tbody>
                <tr>
                  <th scope="row" className="py-1 font-normal text-slate-600">Median</th>
                  <td>{lag.median_minutes.toFixed(0)} min</td>
                </tr>
                <tr>
                  <th scope="row" className="py-1 font-normal text-slate-600">95th percentile</th>
                  <td>{lag.p95_minutes.toFixed(0)} min</td>
                </tr>
                <tr>
                  <th scope="row" className="py-1 font-normal text-slate-600">Longest</th>
                  <td>{lag.max_minutes.toFixed(0)} min</td>
                </tr>
                <tr>
                  <th scope="row" className="py-1 font-normal text-slate-600">Within the {lag.target_minutes}-minute target</th>
                  <td>{Math.round(lag.share_within_target * 100)}% of deploys</td>
                </tr>
              </tbody>
            </table>
          </>
        ) : (
          <p>Not measured yet. The delay is measured on live deploys, and there have been none.</p>
        )}
      </section>

      <section aria-labelledby="stages-heading" className="space-y-3">
        <h2 id="stages-heading" className="text-lg font-semibold">
          Time per step
        </h2>
        {status.stages.length > 0 ? (
          <>
            <p>
              Each step of this run up to the forecasts, in order. Checking the forecasts, recording them and deploying the site come
              after this page was written, so they count in the run times of the last 7 days below.
            </p>
            <table className="num w-full max-w-md text-left text-sm">
              <caption className="sr-only">Seconds per step of this run</caption>
              <thead className="border-b border-slate-300 text-slate-600">
                <tr>
                  <th scope="col" className="py-2 pr-4 font-medium">Step</th>
                  <th scope="col" className="py-2 font-medium">Time</th>
                </tr>
              </thead>
              <tbody>
                {status.stages.map((st, i) => (
                  <tr key={`${st.stage}-${i}`} className="border-b border-slate-100">
                    <th scope="row" className="py-1.5 pr-4 font-normal">{STAGE_NAMES[st.stage] ?? st.stage}</th>
                    <td className="py-1.5">{seconds(st.seconds)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        ) : (
          <p>Not recorded for this run. Only the scheduled pipeline times its steps.</p>
        )}
      </section>

      <section aria-labelledby="history-heading" className="space-y-3">
        <h2 id="history-heading" className="text-lg font-semibold">
          Last 7 days of runs
        </h2>
        {status.history.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="num w-full whitespace-nowrap text-left text-sm">
              <caption className="sr-only">Live runs per day: how many ran, failed, were held or deployed, the longest run and the median update delay</caption>
              <thead className="border-b border-slate-300 text-slate-600">
                <tr>
                  <th scope="col" className="py-2 pr-4 font-medium">Day</th>
                  <th scope="col" className="py-2 pr-4 font-medium">Runs</th>
                  <th scope="col" className="py-2 pr-4 font-medium">Failed</th>
                  <th scope="col" className="py-2 pr-4 font-medium">Held</th>
                  <th scope="col" className="py-2 pr-4 font-medium">Deploys</th>
                  <th scope="col" className="py-2 pr-4 font-medium">Longest run</th>
                  <th scope="col" className="py-2 font-medium">Median delay</th>
                </tr>
              </thead>
              <tbody>
                {status.history.map((d) => (
                  <tr key={d.date} className="border-b border-slate-100">
                    <th scope="row" className="py-1.5 pr-4 font-normal">{formatDate(d.date)}</th>
                    <td className="py-1.5 pr-4">{d.runs}</td>
                    <td className="py-1.5 pr-4">{d.failed}</td>
                    <td className="py-1.5 pr-4">{d.held}</td>
                    <td className="py-1.5 pr-4">{d.deploys}</td>
                    <td className="py-1.5 pr-4">{d.longest_run_seconds === null ? "none" : seconds(d.longest_run_seconds)}</td>
                    <td className="py-1.5">{d.median_lag_minutes === null ? "none" : minutes(d.median_lag_minutes)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p>No live run has been recorded yet. Each day appears here once the scheduled pipeline is live, including days with no run.</p>
        )}
      </section>

      <section aria-labelledby="files-heading" className="space-y-3">
        <h2 id="files-heading" className="text-lg font-semibold">
          State data files
        </h2>
        <p>
          The {status.lis_files.length} LIS files this run checked
          {checked.length > 0 && (
            <>
              {" "}
              at <span className="num">{formatTimestamp(checked[checked.length - 1])}</span>
            </>
          )}
          . History.csv, the official action record, is published nightly and the others about hourly during the session.
        </p>
        <div className="overflow-x-auto">
          <table className="num w-full text-left text-sm">
            <caption className="sr-only">Each LIS file: when it last changed, and the answer to this run&rsquo;s check</caption>
            <thead className="border-b border-slate-300 text-slate-600">
              <tr>
                <th scope="col" className="py-2 pr-4 font-medium">File</th>
                <th scope="col" className="py-2 pr-4 font-medium">Last changed at LIS</th>
                <th scope="col" className="py-2 font-medium">Answer</th>
              </tr>
            </thead>
            <tbody>
              {status.lis_files.map((f) => (
                <tr key={f.file} className="border-b border-slate-100">
                  <th scope="row" className="py-1.5 pr-4 font-normal">{f.file}.csv</th>
                  <td className="py-1.5 pr-4">
                    {f.last_modified_utc ? formatTimestamp(f.last_modified_utc) : "none yet"}
                    {f.age_minutes !== null && <span className="text-slate-600"> ({minutes(f.age_minutes)} before the check)</span>}
                  </td>
                  <td className="py-1.5">{RESPONSE[f.http_status] ?? `HTTP ${f.http_status}`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section aria-labelledby="overdue-heading" className="space-y-2">
        <h2 id="overdue-heading" className="text-lg font-semibold">
          Outcomes waiting on the official record
        </h2>
        {status.overdue_records.length === 0 ? (
          <p>None: no bill is waiting on the record of the governor&rsquo;s action a week past the deadline.</p>
        ) : (
          <ul className="list-disc pl-5">
            {status.overdue_records.map((r) => (
              <li key={r.bill_number}>
                <Link className="underline" href={`/bill/${r.bill_number}`}>
                  {r.bill_number}
                </Link>
                : {r.days_past} days past the {formatDate(r.deadline_date)} deadline
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="tables-heading" className="space-y-3">
        <h2 id="tables-heading" className="text-lg font-semibold">
          Rows per table
        </h2>
        {status.tables.length > 0 ? (
          <details>
            <summary className="cursor-pointer underline">
              The {status.tables.length} tables this run scored from
            </summary>
            <table className="num mt-2 w-full max-w-md text-left text-sm">
              <caption className="sr-only">Rows in each warehouse table</caption>
              <thead className="border-b border-slate-300 text-slate-600">
                <tr>
                  <th scope="col" className="py-2 pr-4 font-medium">Table</th>
                  <th scope="col" className="py-2 font-medium">Rows</th>
                </tr>
              </thead>
              <tbody>
                {status.tables.map((t) => (
                  <tr key={t.table} className="border-b border-slate-100">
                    <th scope="row" className="py-1 pr-4 font-normal font-mono text-xs">{t.table}</th>
                    <td className="py-1">{t.rows.toLocaleString("en-US")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        ) : (
          <p>Not recorded for this run.</p>
        )}
      </section>

      <p className="text-sm text-slate-600">
        Each scheduled run also writes a summary (gate, mode, deploy decision, bills scored) to its GitHub Actions log, and every
        published forecast is kept in a signed, hash-chained audit log. See the{" "}
        <Link className="underline" href="/methodology">
          methodology
        </Link>
        .
      </p>
    </div>
  );
}
