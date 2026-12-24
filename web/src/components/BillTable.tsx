"use client";
// The home page's bill list. The server renders the first PAGE_SIZE bills (by chance) into the
// HTML, so the page is readable before any JavaScript runs. In the browser, this component then
// fetches the full index (/data/bills/index.json, a static file the CDN caches) and runs search,
// filters and sorting over it (lib/search.ts). Sending all ~3,000 rows inside the HTML would
// make the page about ten times heavier on a phone (D-51 build measurements). Only the first
// PAGE_SIZE matches render.
import Link from "next/link";
import { useDeferredValue, useEffect, useMemo, useState } from "react";
import type { BillIndex, IndexRow } from "@/lib/contract";
import { track } from "@/lib/analytics";
import { buildSearch, type Filters, matchRows, NO_FILTERS, queryType } from "@/lib/search";
import { byChance, byNumber, normalizeNumber, PAGE_SIZE } from "@/lib/sort";
import { ForecastCell } from "./Forecast";

type Sort = "p_law" | "number" | "best";
type StageOption = { value: number; label: string };

// `children`: the home page's three lists. They sit between the search form and the table, and
// are hidden while a search or filter is active, so the results follow the form directly.
type Props = { firstRows: IndexRow[]; total: number; stages: StageOption[]; children?: React.ReactNode };

const control = "rounded border border-slate-300 bg-white px-2 py-1.5 text-sm";

function Select({
  id,
  label,
  value,
  onChange,
  children,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (v: string) => void;
  children: React.ReactNode;
}) {
  return (
    <div className="flex min-w-0 flex-col gap-1 text-sm">
      <label htmlFor={id}>{label}</label>
      <select id={id} className={control} value={value} onChange={(e) => onChange(e.target.value)}>
        {children}
      </select>
    </div>
  );
}

export function BillTable({ firstRows, total, stages, children }: Props) {
  const [rows, setRows] = useState(firstRows);
  const [loadError, setLoadError] = useState(false);
  const [query, setQuery] = useState("");
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [sort, setSort] = useState<Sort>("p_law");
  const [shown, setShown] = useState(PAGE_SIZE);
  const deferredQuery = useDeferredValue(query); // typing stays responsive on long lists
  const complete = rows.length === total;
  const isKeyword = deferredQuery.trim() !== "" && !/^(HB|SB)\d*$/.test(normalizeNumber(deferredQuery.trim()));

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

  const search = useMemo(() => buildSearch(rows), [rows]);
  const matches = useMemo(() => {
    const found = matchRows(rows, search, deferredQuery, filters);
    const order = sort === "number" ? byNumber : byChance;
    return found
      .sort((a, b) =>
        sort === "best" && a.score !== null && b.score !== null ? b.score - a.score || order(a.row, b.row) : order(a.row, b.row),
      )
      .map((m) => m.row);
  }, [rows, search, deferredQuery, filters, sort]);

  const setFilter = <K extends keyof Filters>(key: K) => (v: string) => {
    setFilters((f) => ({ ...f, [key]: v as Filters[K] }));
    setShown(PAGE_SIZE);
    track("bill_filter_used", { facet: key });
  };

  // A search is counted once the reader pauses for 1.5 seconds: its kind and how many bills it
  // found, never the words typed.
  useEffect(() => {
    const q = deferredQuery.trim();
    if (!q) return;
    const t = window.setTimeout(() => track("bill_search_used", { query_type: queryType(q, matches), results_count: matches.length }), 1_500);
    return () => window.clearTimeout(t);
  }, [deferredQuery, matches]);
  const filtered = deferredQuery.trim() !== "" || Object.values(filters).some((v) => v !== "all");

  return (
    <div className="space-y-6">
      <form className="space-y-3" role="search" aria-label="Find bills" onSubmit={(e) => e.preventDefault()}>
        <div className="flex flex-col gap-1 text-sm">
          <label htmlFor="bill-search">Search by number, title or patron</label>
          <input
            id="bill-search"
            type="search"
            className={`${control} w-full py-2 text-base`}
            placeholder="e.g. HB 1535, retirement, or a patron's name"
            autoComplete="off"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setShown(PAGE_SIZE);
            }}
          />
        </div>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
          <Select id="bill-chamber" label="Chamber" value={filters.chamber} onChange={setFilter("chamber")}>
            <option value="all">Both</option>
            <option value="House">House bills</option>
            <option value="Senate">Senate bills</option>
          </Select>
          <Select id="bill-party" label="Chief patron's party" value={filters.party} onChange={setFilter("party")}>
            <option value="all">Any</option>
            <option value="D">D</option>
            <option value="R">R</option>
            <option value="I">I</option>
          </Select>
          <Select id="bill-stage" label="Stage" value={filters.stage} onChange={setFilter("stage")}>
            <option value="all">Any stage</option>
            {stages.map((s) => (
              <option key={s.value} value={s.value}>
                {s.label}
              </option>
            ))}
          </Select>
          <Select id="bill-forecast" label="Forecast" value={filters.forecast} onChange={setFilter("forecast")}>
            <option value="all">Any</option>
            <option value="likely">Likely (70% or more)</option>
            <option value="toss_up">Toss-up (30–69%)</option>
            <option value="long_shot">Long shot (under 30%)</option>
            <option value="awaiting_record">Awaiting official record</option>
            <option value="decided">Decided</option>
          </Select>
          <Select
            id="bill-sort"
            label="Sort by"
            value={sort}
            onChange={(v) => {
              setSort(v as Sort);
              track("bill_filter_used", { facet: "sort" });
            }}
          >
            <option value="p_law">Chance of becoming law</option>
            <option value="number">Bill number</option>
            {isKeyword && <option value="best">Best match</option>}
          </Select>
        </div>
      </form>

      {!filtered && children}

      <section aria-labelledby="bills-heading">
      <h2 id="bills-heading" className="mb-2 text-lg font-semibold">
        {filtered ? "Matching bills" : "All bills"}
      </h2>
      <p className="mb-2 text-sm text-slate-600 num" aria-live="polite">
        {!complete
          ? loadError
            ? `Showing the top ${rows.length} of ${total} bills; the full list could not be loaded. Reload the page to try again.`
            : `Showing the top ${rows.length} of ${total} bills; loading the full list…`
          : !filtered
            ? `${total} bills`
            : `${matches.length} of ${total} bills match`}
      </p>

      {matches.length === 0 ? (
        <div className="rounded-lg border border-dashed border-slate-300 p-6 text-center text-sm text-slate-700">
          {total === 0 ? (
            <p>No bills have been filed for this session yet.</p>
          ) : (
            <>
              <p className="font-medium">No bills match.</p>
              <p className="mt-1">Try a bill number such as HB 1, fewer words, or clear a filter.</p>
              <button
                type="button"
                className="mt-3 rounded border border-slate-300 px-3 py-1.5 hover:bg-slate-50"
                onClick={() => {
                  setQuery("");
                  setFilters(NO_FILTERS);
                }}
              >
                Clear search and filters
              </button>
            </>
          )}
        </div>
      ) : (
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
                <span className="sm:hidden">Chance</span>
                <span className="hidden sm:inline">Chance of becoming law</span>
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
                    {r.is_carryover ? " · from 2026" : ""}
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
      )}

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
    </div>
  );
}
