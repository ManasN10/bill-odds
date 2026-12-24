import { describe, expect, it } from "vitest";
import { sortRows, splitRanked } from "./sortTable";

const rows = [
  { name: "B", v: 0.2, n: 12 },
  { name: "A", v: null, n: 0 },
  { name: "C", v: 0.9, n: 3 },
  { name: "D", v: 0.2, n: 40 },
];

describe("sortRows", () => {
  it("puts missing values last in both directions", () => {
    expect(
      sortRows(
        rows,
        (r) => r.v,
        "desc",
        (r) => r.name,
      ).map((r) => r.name),
    ).toEqual(["C", "B", "D", "A"]);
    expect(
      sortRows(
        rows,
        (r) => r.v,
        "asc",
        (r) => r.name,
      ).map((r) => r.name),
    ).toEqual(["B", "D", "C", "A"]);
  });
});

describe("splitRanked", () => {
  it("never ranks a member with fewer than the minimum bills", () => {
    const { ranked, unranked } = splitRanked(rows, (r) => r.n, 10);
    expect(ranked.map((r) => r.name)).toEqual(["B", "D"]);
    expect(unranked.map((r) => r.name)).toEqual(["A", "C"]);
  });
});
