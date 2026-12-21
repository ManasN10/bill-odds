"use client";
// The home page's bill list. The server renders the first PAGE_SIZE bills (by chance) into the
// HTML, so the page is readable before any JavaScript runs. In the browser, this component then
// fetches the full index (/data/bills/index.json, a static file the CDN caches) and runs search,
// filters and sorting over it. Sending all ~3,000 rows inside the HTML would make the page about
// ten times heavier on a phone (D-51 build measurements). Only the first PAGE_SIZE matches render.
import Link from "next/link";
import { useDeferredValue, useEffect, useMemo, useState } from "react";
import type { BillIndex, IndexRow } from "@/lib/contract";
import { byChance, byNumber, normalizeNumber, PAGE_SIZE } from "@/lib/sort";
import { ForecastCell } from "./Forecast";

type Sort = "p_law" | "number";
type StageOption = { value: number; label: string };

type Props = { firstRows: IndexRow[]; total: number; stages: StageOption[] };

export function BillTable({ firstRows, total, stages }: Props) {
  const [rows, setRows] = useState(firstRows);
  const [loadError, setLoadError] = useState(false);
  const [query, setQuery] = useState("");
  const [chamber, setChamber] = useState("all");
  const [stage, setStage] = useState("all");
  const [sort, setSort] = useState<Sort>("p_law");
  const [shown, setShown] = useState(PAGE_SIZE);
  const deferredQuery = useDeferredValue(query); // typing stays responsive on long lists
  const complete = rows.length === total;

  // The full index was validated against the contract at build time, from this same file.
  useEffect(() => {
    let active = true;
    fetch("/data/bills/index.json")
      .then((r) => (r.ok ? (r.json() as Promise<BillIndex>) : Promise.reject(r.status)))
      .then((data) => active && setRows(data.bills))
      .catch(() => active && setLoadError(true));
    return () => {
      active = false;
    };
  }, []);

  const matches = useMemo(() => {
    const q = deferredQuery.trim().toLowerCase();
    const asNumber = normalizeNumber(deferredQuery.trim());
    return rows
      .filter((r) => chamber === "all" || r.chamber === chamber)
      .filter((r) => stage === "all" || r.stage === Number(stage))
      .filter(
        (r) =>
          !q || r.bill_number.startsWith(asNumber) || r.title_short.toLowerCase().includes(q),
      )
      .sort(sort === "p_law" ? byChance : byNumber);
  }, [rows, deferredQuery, chamber, stage, sort]);

  const control = "rounded border border-slate-300 bg-white px-2 py-1.5 text-sm";
  return (
    <section aria-labelledby="bills-heading">
      <h2 id="bills-heading" className="sr-only">
        Bills
      </h2>
      <form className="mb-4 flex flex-wrap items-end gap-3" onSubmit={(e) => e.preventDefault()}>
        <div className="flex min-w-48 flex-1 flex-col gap-1 text-sm">
          <label htmlFor="bill-search">Search by number or title</label>
          <input
            id="bill-search"
            type="search"
            className={control}
            placeholder="e.g. HB1535 or retirement"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setShown(PAGE_SIZE);
            }}
          />
        </div>
        <div className="flex flex-col gap-1 text-sm">
          <label htmlFor="bill-chamber">Chamber</label>
          <select id="bill-chamber" className={control} value={chamber} onChange={(e) => setChamber(e.target.value)}>
            <option value="all">Both</option>
            <option value="House">House bills</option>
            <option value="Senate">Senate bills</option>
          </select>
        </div>
        <div className="flex flex-col gap-1 text-sm">
          <label htmlFor="bill-stage">Stage</label>
          <select id="bill-stage" className={control} value={stage} onChange={(e) => setStage(e.target.value)}>
            <option value="all">Any stage</option>
            {stages.map((s) => (
              <option key={s.value} value={s.value}>
                {s.label}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1 text-sm">
          <label htmlFor="bill-sort">Sort by</label>
          <select id="bill-sort" className={control} value={sort} onChange={(e) => setSort(e.target.value as Sort)}>
            <option value="p_law">Chance of becoming law</option>
            <option value="number">Bill number</option>
          </select>
        </div>
      </form>

      <p className="mb-2 text-sm text-slate-600 tabular-nums" aria-live="polite">
        {!complete
          ? loadError
            ? `Showing the top ${rows.length} of ${total} bills; the full list could not be loaded.`
            : `Showing the top ${rows.length} of ${total} bills; loading the full list…`
          : matches.length === total
            ? `${total} bills`
            : `${matches.length} of ${total} bills match`}
      </p>

      <table className="w-full border-collapse text-left">
        <caption className="sr-only">
          Bills with their chance of becoming law, or their outcome if already decided
        </caption>
        <thead className="border-b border-slate-300 text-xs uppercase tracking-wide text-slate-600">
          <tr>
            <th scope="col" className="py-2 pr-3 font-medium">
              Bill
            </th>
            <th scope="col" className="hidden py-2 pr-3 font-medium md:table-cell">
              Stage
            </th>
            <th scope="col" className="py-2 font-medium">
              Chance of becoming law
            </th>
          </tr>
        </thead>
        <tbody>
          {matches.slice(0, shown).map((r) => (
            <tr key={r.bill_number} className="border-b border-slate-100 align-top">
              <td className="py-2.5 pr-3">
                <Link href={`/bill/${r.bill_number}`} className="font-semibold underline-offset-2 hover:underline">
                  {r.bill_number}
                </Link>{" "}
                <span className="text-slate-800">{r.title_short}</span>
                <span className="mt-0.5 block text-sm text-slate-600">
                  {r.patron_name ?? "Patron not listed"}
                  {r.patron_party ? ` (${r.patron_party})` : ""}
                  <span className="md:hidden"> · {r.stage_label}</span>
                </span>
              </td>
              <td className="hidden py-2.5 pr-3 text-sm text-slate-700 md:table-cell">{r.stage_label}</td>
              <td className="py-2.5">
                <ForecastCell row={r} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {matches.length > shown && (
        <button
          type="button"
          className="mt-4 rounded border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-50"
          onClick={() => setShown((n) => n + PAGE_SIZE)}
        >
          Show {Math.min(PAGE_SIZE, matches.length - shown)} more
        </button>
      )}
    </section>
  );
}
