import { describe, expect, it } from "vitest";
import { markersOnLine, trajectorySummary } from "./trajectory";

const traj = [
  { date: "2026-12-01", p_law: 0.3 },
  { date: "2026-12-08", p_law: 0.25 },
  { date: "2026-12-15", p_law: 0.41 },
];

describe("markersOnLine", () => {
  it("puts an event on the forecast of its day or the latest one before it", () => {
    const m = markersOnLine(traj, [
      { date: "2026-11-20", kind: "filed", text: "Prefiled" },
      { date: "2026-12-08", kind: "referred", text: "Referred" },
      { date: "2026-12-10", kind: "subcommittee", text: "Subcommittee recommends reporting" },
    ]);
    expect(m.map((x) => [x.kind, x.p_law, x.on])).toEqual([
      ["referred", 0.25, "2026-12-08"],
      ["subcommittee", 0.25, "2026-12-08"],
    ]);
  });
});

describe("trajectorySummary", () => {
  it("names the start, the end, the high and the low", () => {
    expect(trajectorySummary(traj)).toBe(
      "From 30% on Dec 1, 2026 to 41% on Dec 15, 2026, over 3 forecasts. Highest 41% (Dec 15, 2026), lowest 25% (Dec 8, 2026).",
    );
  });
  it("handles one point and none", () => {
    expect(trajectorySummary(traj.slice(0, 1))).toBe("One forecast so far: 30% on Dec 1, 2026.");
    expect(trajectorySummary([])).toBe("There are no forecasts for this bill yet.");
  });
});
