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
