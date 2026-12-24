"use client";
// Every member of the session, with what their bills did in the comparison session. Sorting by a
// number ranks only members with at least `min_bills_to_rank` bills that session; the rest are
// listed below by name with their numbers still shown, so nobody is ordered on a handful of
// bills. Party is text (D, R, I), never a color.
import Link from "next/link";
import { useState } from "react";
import type { Legislators } from "@/lib/contract";
import { rateWithCount, sharePercent } from "@/lib/format";
import { type Direction, sortRows, splitRanked } from "@/lib/sortTable";

type Row = Legislators["members"][number];
type Key = "name" | "now" | "filed" | "law" | "bipartisan" | "les";

const VALUE: Record<Key, (r: Row) => number | string | null> = {
  name: (r) => r.name,
  now: (r) => r.n_bills_now,
  filed: (r) => r.comparison?.n_bills ?? null,
  law: (r) => r.comparison?.rate_m4 ?? null,
  bipartisan: (r) => r.comparison?.bipartisan_copatron_index ?? null,
  les: (r) => r.comparison?.les_score ?? null,
};
// Counts are not rankings of performance, so they sort everyone; rates and scores split.
const RANKS: Record<Key, boolean> = {
  name: false,
  now: false,
  filed: false,
  law: true,
  bipartisan: true,
  les: true,
};

const control = "rounded border border-slate-300 bg-white px-2 py-1.5";

function Header({
  k,
  label,
  sort,
  onSort,
  className = "",
}: {
  k: Key;
  label: React.ReactNode;
  sort: [Key, Direction];
  onSort: (k: Key) => void;
  className?: string;
}) {
  const active = sort[0] === k;
  return (
    <th
      scope="col"
      aria-sort={active ? (sort[1] === "asc" ? "ascending" : "descending") : "none"}
      className={`py-2 pr-3 font-medium ${className}`}
    >
      <button
        type="button"
        onClick={() => onSort(k)}
        className="inline-flex items-center gap-1 text-left uppercase tracking-wide hover:text-slate-900"
      >
        {label}
        <span aria-hidden="true" className="text-[10px]">
          {active ? (sort[1] === "asc" ? "\u25B2" : "\u25BC") : "\u21C5"}
        </span>
      </button>
    </th>
  );
}

function MemberRow({ r, year }: { r: Row; year: number | null }) {
  const c = r.comparison;
  return (
    <tr className="border-b border-slate-100 align-top text-sm">
      <td className="py-2.5 pr-3">
        <Link href={`/legislators/${r.id}`} className="font-semibold underline-offset-2 hover:underline">
          {r.name}
        </Link>
        <span className="block text-slate-600">
          {r.chamber}
          {r.district && ` · ${r.district}`}
          {r.party && ` · ${r.party}`}
          <span className="sm:hidden">
            {" "}
            · {r.n_bills_now} {r.n_bills_now === 1 ? "bill" : "bills"} now
          </span>
        </span>
      </td>
      <td className="hidden whitespace-nowrap py-2.5 pr-3 sm:table-cell">{r.n_bills_now}</td>
      <td className="whitespace-nowrap py-2.5 pr-3">{c ? rateWithCount(c.rate_m4, c.n_m4, c.n_bills) : `did not serve in ${year}`}</td>
      <td className="hidden whitespace-nowrap py-2.5 pr-3 md:table-cell">
        {c && c.chamber_median_rate_m4 !== null ? sharePercent(c.chamber_median_rate_m4) : "—"}
        {" / "}
        {c && c.party_median_rate_m4 !== null && c.party ? `${sharePercent(c.party_median_rate_m4)} (${c.party})` : "—"}
      </td>
      <td className="hidden whitespace-nowrap py-2.5 pr-3 lg:table-cell">
        {c ? rateWithCount(c.bipartisan_copatron_index, c.n_bills_bipartisan, c.n_bills) : "—"}
      </td>
      <td className="hidden whitespace-nowrap py-2.5 pr-3 lg:table-cell">{c?.les_score != null ? c.les_score.toFixed(2) : "—"}</td>
    </tr>
  );
}

export function LegislatorTable({ data }: { data: Legislators }) {
  const [sort, setSort] = useState<[Key, Direction]>(["name", "asc"]);
  const [chamber, setChamber] = useState("");
  const [query, setQuery] = useState("");
  const onSort = (k: Key) =>
    setSort(([key, dir]) => (key === k ? [k, dir === "asc" ? "desc" : "asc"] : [k, k === "name" ? "asc" : "desc"]));
  const q = query.trim().toLowerCase();
  const shown = data.members.filter(
    (m) =>
      (!chamber || m.chamber === chamber) &&
      (!q || m.name.toLowerCase().includes(q) || (m.district ?? "").toLowerCase().includes(q)),
  );
  const year = data.comparison_year;
  const min = data.min_bills_to_rank;
  const byName = (r: Row) => r.name;
  let ranked = shown;
  let unranked: Row[] = [];
  if (RANKS[sort[0]]) ({ ranked, unranked } = splitRanked(shown, (r) => r.comparison?.n_bills ?? null, min));
  ranked = sortRows(ranked, VALUE[sort[0]], sort[1], byName);
  unranked = sortRows(unranked, VALUE.name, "asc", byName);

  const head = (
    <thead className="border-b border-slate-300 text-xs text-slate-600">
      <tr>
        <Header k="name" label="Member" sort={sort} onSort={onSort} />
        <Header k="now" label="Bills now" sort={sort} onSort={onSort} className="hidden sm:table-cell" />
        <Header k="law" label={`Became law, ${year}`} sort={sort} onSort={onSort} />
        {/* Medians are the same for every member of a group, so this column does not sort. */}
        <th scope="col" className="hidden py-2 pr-3 font-medium uppercase tracking-wide md:table-cell">
          Median: chamber / party
        </th>
        <Header
          k="bipartisan"
          label="Bipartisan co-patrons"
          sort={sort}
          onSort={onSort}
          className="hidden lg:table-cell"
        />
        <Header k="les" label="Effectiveness" sort={sort} onSort={onSort} className="hidden lg:table-cell" />
      </tr>
    </thead>
  );
  return (
    <div className="space-y-4">
      <form
        className="flex flex-wrap items-end gap-3"
        role="search"
        aria-label="Find members"
        onSubmit={(e) => e.preventDefault()}
      >
        <label className="flex min-w-0 grow flex-col gap-1 text-sm">
          <span className="font-medium">Name or district</span>
          <input
            className={`${control} w-full text-base`}
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="e.g. HD-021"
          />
        </label>
        <label className="flex flex-col gap-1 text-sm">
          <span className="font-medium">Chamber</span>
          <select className={control} value={chamber} onChange={(e) => setChamber(e.target.value)}>
            <option value="">Both</option>
            <option value="House">House</option>
            <option value="Senate">Senate</option>
          </select>
        </label>
      </form>
      <p className="num text-sm text-slate-600" aria-live="polite">
        {shown.length} of {data.members.length} members
        {RANKS[sort[0]] && ` · ranked: ${ranked.length}, with at least ${min} bills in ${year}`}
      </p>
      <div className="overflow-x-auto">
        <table className="num w-full border-collapse text-left">
          <caption className="sr-only">
            Members of the {data.session_year} General Assembly and what their bills did in {year}. Sort with the column
            buttons.
          </caption>
          {head}
          <tbody>
            {ranked.map((r) => (
              <MemberRow key={r.id} r={r} year={year} />
            ))}
          </tbody>
          {unranked.length > 0 && (
            <tbody>
              <tr>
                <th colSpan={6} scope="rowgroup" className="pb-1 pt-5 text-left text-sm font-semibold">
                  Not ranked: fewer than {min} bills in {year}, or not in office then ({unranked.length})
                </th>
              </tr>
              {unranked.map((r) => (
                <MemberRow key={r.id} r={r} year={year} />
              ))}
            </tbody>
          )}
        </table>
      </div>
    </div>
  );
}
