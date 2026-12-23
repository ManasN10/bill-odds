import { describe, expect, it } from "vitest";
import type { IndexRow } from "./contract";
import { buildSearch, matchRows, NO_FILTERS } from "./search";

const row = (n: string, title: string, extra: Partial<IndexRow> = {}): IndexRow => ({
  bill_number: n,
  title_short: title,
  chamber: n.startsWith("HB") ? "House" : "Senate",
  patron_name: "Example Patron",
  patron_party: "D",
  stage: 0,
  stage_label: "Not yet reported from committee",
  p_law: 0.4,
  tier: "toss_up",
  status: "open",
  is_carryover: false,
  updated_at: "2027-01-12",
  p_law_change_24h: null,
  ...extra,
});

const rows = [
  row("HB12", "Retirement; local employees."),
  row("HB120", "Schools; reading specialists."),
  row("HB1203", "Firearms; storage.", { patron_name: "Pat Smith", patron_party: "R" }),
  row("SB12", "Retirement; teachers.", { tier: "likely", p_law: 0.8 }),
  row("SB13", "Highways; tolls.", { status: "awaiting_record", p_law: null, tier: null }),
  row("SB14", "Taxes; exemption.", { status: "failed", p_law: null, tier: null }),
];
const search = buildSearch(rows);
const numbers = (q: string, f = NO_FILTERS) => matchRows(rows, search, q, f).map((m) => m.row.bill_number);

describe("bill number queries", () => {
  it.each(["HB 12", "hb12", "HB0012", " hb 12 "])("%s finds HB12 and the numbers it starts", (q) => {
    expect(numbers(q)).toEqual(["HB12", "HB120", "HB1203"]);
  });
  it("a bare chamber prefix lists that chamber", () => {
    expect(numbers("sb")).toEqual(["SB12", "SB13", "SB14"]);
  });
});

describe("keyword queries", () => {
  it("finds words in titles, as a prefix while typing", () => {
    expect(numbers("retire").sort()).toEqual(["HB12", "SB12"]);
  });
  it("needs every word to match", () => {
    expect(numbers("retirement teachers")).toEqual(["SB12"]);
  });
  it("tolerates a typo", () => {
    expect(numbers("firarms")).toEqual(["HB1203"]);
  });
  it("finds a patron by name", () => {
    expect(numbers("smith")).toEqual(["HB1203"]);
  });
});

describe("filters", () => {
  it("party is the chief patron's party", () => {
    expect(numbers("", { ...NO_FILTERS, party: "R" })).toEqual(["HB1203"]);
  });
  it("separates bills awaiting a record from decided ones", () => {
    expect(numbers("", { ...NO_FILTERS, forecast: "awaiting_record" })).toEqual(["SB13"]);
    expect(numbers("", { ...NO_FILTERS, forecast: "decided" })).toEqual(["SB14"]);
  });
  it("combine with a search", () => {
    expect(numbers("retire", { ...NO_FILTERS, forecast: "likely" })).toEqual(["SB12"]);
  });
});
