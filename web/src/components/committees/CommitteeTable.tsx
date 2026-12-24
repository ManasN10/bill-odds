"use client";
// Every committee, sortable by any column. Rates come from mart_committee_bi as stored and are
// shown with their counts. The table renders sorted by name on the server, so it reads the same
// before the script loads; the sort buttons only reorder it.
// Median days to first action leaves out stays that never had an action: bills left in
// committee, and the empty same-day stay LIS writes when a report and a rereferral are recorded
// as two rows (D-59). The count of those empty stays is not shown.
import Link from "next/link";
import { useState } from "react";
import type { Committees } from "@/lib/contract";
import { rateWithCount } from "@/lib/format";
import { type Direction, sortRows } from "@/lib/sortTable";

type Row = Committees["committees"][number];
type Key = "name" | "referred" | "kill" | "noVote" | "amended" | "days" | "open";

const VALUE: Record<Key, (r: Row) => number | string | null> = {
  name: (r) => `${r.chamber} ${r.name}`,
  referred: (r) => r.comparison?.n_bills_referred ?? null,
  kill: (r) => r.comparison?.kill_rate ?? null,
  noVote: (r) => r.comparison?.no_vote_death_rate ?? null,
  amended: (r) => r.comparison?.friction_rate ?? null,
  days: (r) => r.comparison?.median_days_to_first_action ?? null,
  open: (r) => r.now?.n_open_now ?? null,
};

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

export function CommitteeTable({ data }: { data: Committees }) {
  const [sort, setSort] = useState<[Key, Direction]>(["name", "asc"]);
  const onSort = (k: Key) =>
    setSort(([key, dir]) => (key === k ? [k, dir === "asc" ? "desc" : "asc"] : [k, k === "name" ? "asc" : "desc"]));
  const rows = sortRows(data.committees, VALUE[sort[0]], sort[1], (r) => r.id);
  const year = data.comparison_year;
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left">
        <caption className="sr-only">
          Committees of the {data.session_year} session, with how each handled bills in {year}. Sort with the column
          buttons.
        </caption>
        <thead className="border-b border-slate-300 text-xs text-slate-600">
          <tr>
            <Header k="name" label="Committee" sort={sort} onSort={onSort} />
            <Header k="referred" label={`Bills ${year}`} sort={sort} onSort={onSort} className="hidden sm:table-cell" />
            <Header k="kill" label="Stopped in committee" sort={sort} onSort={onSort} />
            <Header k="noVote" label="No recorded vote" sort={sort} onSort={onSort} className="hidden md:table-cell" />
            <Header k="amended" label="Amended when reported" sort={sort} onSort={onSort} className="hidden xl:table-cell" />
            <Header k="days" label="Median days to first action" sort={sort} onSort={onSort} className="hidden lg:table-cell" />
            <Header k="open" label="In committee now" sort={sort} onSort={onSort} className="hidden sm:table-cell" />
          </tr>
        </thead>
        <tbody className="num">
          {rows.map((r) => {
            const c = r.comparison;
            return (
              <tr key={r.id} className="border-b border-slate-100 align-top text-sm">
                <td className="py-2.5 pr-3">
                  <Link href={`/committees/${r.id}`} className="font-semibold underline-offset-2 hover:underline">
                    {r.name}
                  </Link>
                  <span className="block text-slate-600">
                    {r.chamber}
                    {r.is_money_committee && " · money committee"}
                    <span className="sm:hidden">{c && ` · ${c.n_bills_referred} bills in ${year}`}</span>
                  </span>
                </td>
                <td className="hidden whitespace-nowrap py-2.5 pr-3 sm:table-cell">{c ? c.n_bills_referred : "—"}</td>
                <td className="whitespace-nowrap py-2.5 pr-3">{c ? rateWithCount(c.kill_rate, c.n_killed, c.n_bills_referred) : "—"}</td>
                <td className="hidden whitespace-nowrap py-2.5 pr-3 md:table-cell">
                  {c ? rateWithCount(c.no_vote_death_rate, c.n_no_vote_deaths, c.n_bills_referred) : "—"}
                </td>
                <td className="hidden whitespace-nowrap py-2.5 pr-3 xl:table-cell">
                  {c ? rateWithCount(c.friction_rate, c.n_reported_amended, c.n_reported, "reports") : "—"}
                </td>
                <td className="hidden whitespace-nowrap py-2.5 pr-3 lg:table-cell">
                  {c?.median_days_to_first_action != null ? c.median_days_to_first_action : "—"}
                </td>
                <td className="hidden whitespace-nowrap py-2.5 pr-3 sm:table-cell">{r.now ? r.now.n_open_now : "none yet"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
