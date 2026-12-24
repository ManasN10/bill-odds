// Sorting for the committee and member tables. A missing value always sorts last, whichever the
// direction, so a committee with no votes or a member with no bills never tops a list.
export type Direction = "asc" | "desc";

export function compareNullable(a: number | string | null, b: number | string | null, dir: Direction): number {
  if (a === null && b === null) return 0;
  if (a === null) return 1;
  if (b === null) return -1;
  const c = typeof a === "string" ? a.localeCompare(b as string) : a - (b as number);
  return dir === "asc" ? c : -c;
}

export function sortRows<T>(
  rows: T[],
  value: (r: T) => number | string | null,
  dir: Direction,
  tieBreak: (r: T) => string,
): T[] {
  return [...rows].sort((x, y) => compareNullable(value(x), value(y), dir) || tieBreak(x).localeCompare(tieBreak(y)));
}

// Members are ranked only on a session with at least `min` bills (owner, 2026-12-23). Sorting by
// a rate splits the list: ranked members in order, then everyone else by name, never ordered by
// a number that rests on a handful of bills.
export function splitRanked<T>(
  rows: T[],
  billCount: (r: T) => number | null,
  min: number,
): { ranked: T[]; unranked: T[] } {
  const ranked: T[] = [];
  const unranked: T[] = [];
  for (const r of rows) ((billCount(r) ?? 0) >= min ? ranked : unranked).push(r);
  return { ranked, unranked };
}
