import type { Metadata } from "next";
import { getMeta } from "@/lib/data";
import { TrackedDownload } from "@/components/Tracked";
import { COLUMNS } from "@/content/download";
import { formatTimestamp } from "@/lib/format";

export const metadata: Metadata = {
  title: "Download",
  description: "Download every forecast as a CSV file, with its checksum and a column dictionary.",
  alternates: { canonical: "/download" },
};

export default async function DownloadPage() {
  const meta = await getMeta();
  const d = meta.download;
  const href = `/data/${d.path}`;
  const file = d.path.split("/").pop();
  return (
    <div className="max-w-3xl space-y-8 text-slate-800">
      <header className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight">Download</h1>
        <p className="text-lg">Every forecast on the site, one row per bill, as a CSV file you can open in any spreadsheet.</p>
      </header>

      <section aria-labelledby="file-heading" className="space-y-3 rounded-lg border border-slate-200 p-4">
        <h2 id="file-heading" className="text-lg font-semibold">
          {meta.session_year} forecasts
        </h2>
        <p>
          <TrackedDownload href={href} download className="inline-block rounded bg-slate-900 px-4 py-2 font-medium text-white hover:bg-slate-700">
            Download {file}
          </TrackedDownload>
        </p>
        <dl className="num grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
          <dt className="text-slate-600">Bills</dt>
          <dd>{d.rows.toLocaleString("en-US")}</dd>
          <dt className="text-slate-600">Size</dt>
          <dd>{(d.bytes / 1024).toFixed(0)} KB</dd>
          <dt className="text-slate-600">Made</dt>
          <dd>{formatTimestamp(meta.generated_at_utc)}</dd>
          <dt className="text-slate-600">Model</dt>
          <dd className="pct">{meta.model_version}</dd>
          <dt className="text-slate-600">SHA-256</dt>
          <dd className="pct break-all">{d.sha256}</dd>
        </dl>
        <p className="text-sm text-slate-700">
          The SHA-256 checksum lets you confirm the file is the one published here: on a Mac or Linux, run{" "}
          <code className="pct rounded bg-slate-100 px-1">shasum -a 256 {file}</code>; on Windows,{" "}
          <code className="pct rounded bg-slate-100 px-1">certutil -hashfile {file} SHA256</code>.
        </p>
        {meta.preview && (
          <p className="text-sm font-medium text-slate-900">This is a preview: the file holds the preview&apos;s forecasts, not published ones.</p>
        )}
      </section>

      <section aria-labelledby="columns-heading" className="space-y-2">
        <h2 id="columns-heading" className="text-lg font-semibold">
          Columns
        </h2>
        <table className="w-full border-collapse text-left text-sm">
          <caption className="sr-only">Columns of the forecasts file, in order.</caption>
          <thead className="border-b border-slate-300 text-xs uppercase tracking-wide text-slate-600">
            <tr>
              <th scope="col" className="py-1.5 pr-3 font-medium">Column</th>
              <th scope="col" className="py-1.5 font-medium">Meaning</th>
            </tr>
          </thead>
          <tbody>
            {COLUMNS.map(([name, text]) => (
              <tr key={name} className="border-b border-slate-100 align-top">
                <th scope="row" className="pct py-1.5 pr-3 font-normal">
                  {name}
                </th>
                <td className="py-1.5">{text}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section aria-labelledby="terms-heading" className="space-y-2">
        <h2 id="terms-heading" className="text-lg font-semibold">
          Credit and reuse
        </h2>
        <p>
          The forecasts are derived from the{" "}
          <a href={meta.source_url} className="underline underline-offset-2">
            Virginia Legislative Information System data files
          </a>
          , with history before 2023 from LegiScan (CC BY 4.0). If you use them, please credit &ldquo;{meta.site.name}&rdquo; and the
          Virginia Legislative Information System, and give the date of the file. The raw LIS files are not redistributed here.
        </p>
        <p>
          <span className="font-medium">License.</span> The forecasts and the fields {meta.site.name} derives (p_law, tier,
          p_law_change_24h, status, stage, stage_label and the other columns {meta.site.name} computes) are licensed under{" "}
          <a href="https://creativecommons.org/licenses/by/4.0/" className="underline underline-offset-2">
            Creative Commons Attribution 4.0 (CC BY 4.0)
          </a>
          . The license does not cover bill titles, patron names or any other text from the Legislative Information System:
          those come from LIS, under its own terms, and {meta.site.name} cannot license them to you.
        </p>
        <p className="text-sm text-slate-700">
          Each file is made by the same run that updates the site, and a check confirms that every chance in it equals the chance shown
          on the site before either is published.
        </p>
      </section>
    </div>
  );
}
