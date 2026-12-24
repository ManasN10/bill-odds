// Search and filters for the home page's bill list, kept pure so they are unit-tested.
//
// A query that looks like a bill number ("HB 123", "hb0123", "sb12") matches bill numbers by
// prefix, so "HB12" also finds HB120-HB129 while typing. Anything else is a keyword search
// with MiniSearch over the title and the chief patron's name: every word must match, the last
// word as a prefix (results appear while typing), with a little fuzziness for typos.
import MiniSearch from "minisearch";
import type { IndexRow } from "./contract";
import { normalizeNumber } from "./sort";

export type Filters = {
  chamber: "all" | IndexRow["chamber"];
  party: "all" | "D" | "R" | "I";
  stage: "all" | `${number}`;
  forecast: "all" | NonNullable<IndexRow["tier"]> | "awaiting_record" | "decided";
};

export const NO_FILTERS: Filters = { chamber: "all", party: "all", stage: "all", forecast: "all" };

const NUMBER_QUERY = /^(HB|SB)\d*$/;

export function buildSearch(rows: IndexRow[]): MiniSearch<IndexRow> {
  const index = new MiniSearch<IndexRow>({
    idField: "bill_number",
    fields: ["title_short", "patron_name"],
    searchOptions: { boost: { title_short: 2 }, combineWith: "AND", prefix: true, fuzzy: 0.2 },
  });
  index.addAll(rows);
  return index;
}

export function passesFilters(r: IndexRow, f: Filters): boolean {
  if (f.chamber !== "all" && r.chamber !== f.chamber) return false;
  if (f.party !== "all" && r.patron_party !== f.party) return false;
  if (f.stage !== "all" && r.stage !== Number(f.stage)) return false;
  if (f.forecast === "decided") return r.p_law === null && r.status !== "awaiting_record";
  if (f.forecast === "awaiting_record") return r.status === "awaiting_record";
  if (f.forecast !== "all") return r.tier === f.forecast;
  return true;
}

// The rows that match, with a relevance score for keyword searches (null otherwise).
export function matchRows(
  rows: IndexRow[],
  search: MiniSearch<IndexRow> | null,
  query: string,
  filters: Filters,
): { row: IndexRow; score: number | null }[] {
  const q = query.trim();
  const filtered = rows.filter((r) => passesFilters(r, filters));
  if (!q) return filtered.map((row) => ({ row, score: null }));
  const asNumber = normalizeNumber(q);
  if (NUMBER_QUERY.test(asNumber)) {
    return filtered.filter((r) => r.bill_number.startsWith(asNumber)).map((row) => ({ row, score: null }));
  }
  if (!search) return [];
  const scores = new Map(search.search(q).map((h) => [h.id as string, h.score]));
  return filtered.filter((r) => scores.has(r.bill_number)).map((row) => ({ row, score: scores.get(row.bill_number)! }));
}

// What kind of search a query was, for analytics (lib/analytics.ts): a bill number, a patron's
// name (the query is part of a matching bill's chief patron), or keywords. The query itself is
// never sent.
export function queryType(query: string, results: IndexRow[]): "bill_number" | "patron" | "keyword" {
  const q = query.trim();
  if (NUMBER_QUERY.test(normalizeNumber(q))) return "bill_number";
  const lower = q.toLowerCase();
  if (results.some((r) => r.patron_name?.toLowerCase().includes(lower))) return "patron";
  return "keyword";
}
