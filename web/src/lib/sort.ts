// Ordering and search helpers shared by the server-rendered page and the client bill list.
import type { IndexRow } from "./contract";

export const PAGE_SIZE = 100;

// "hb 12", "HB0012" and "hb12" all mean HB12.
export function normalizeNumber(q: string): string {
  return q.toUpperCase().replace(/\s+/g, "").replace(/^(HB|SB)0+/, "$1");
}

// HB before SB, then by number: HB2 before HB10.
export function byNumber(a: IndexRow, b: IndexRow): number {
  const prefix = a.bill_number.slice(0, 2).localeCompare(b.bill_number.slice(0, 2));
  return prefix || Number(a.bill_number.slice(2)) - Number(b.bill_number.slice(2));
}

// Highest chance first; resolved bills (no probability) after every open bill.
export function byChance(a: IndexRow, b: IndexRow): number {
  return (b.p_law ?? -1) - (a.p_law ?? -1) || byNumber(a, b);
}

