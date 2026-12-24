// The site's number and date wording (D-51 rules: whole percentages, never 0% or 100%).
import { describe, expect, it } from "vitest";
import {
  awaitingText,
  countdownText,
  formatChange,
  formatDate,
  formatPercent,
  naturalFrequency,
  rateWithCount,
  sharePercent,
  sessionDayText,
  wholePercent,
} from "./format";

describe("rateWithCount", () => {
  it("shows the count beside every rate", () => {
    expect(rateWithCount(0.5714285714285714, 8, 14)).toBe("57% (8 of 14)");
    expect(rateWithCount(0.2, 1, 5, "votes")).toBe("20% (1 of 5)");
  });
  it("can say 0% and 100% for past bills", () => {
    expect(sharePercent(0)).toBe("0%");
    expect(sharePercent(1)).toBe("100%");
    expect(rateWithCount(0, 0, 12)).toBe("0% (0 of 12)");
  });
  it("names a rate with nothing under it", () => {
    expect(rateWithCount(null, 0, 0)).toBe("no bills");
    expect(rateWithCount(null, 0, 0, "votes")).toBe("no votes");
  });
});

describe("formatPercent", () => {
  it.each([
    [0.001, "<1%"],
    [0.004999, "<1%"],
    [0.005, "1%"],
    [0.295, "30%"],
    [0.2949, "29%"],
    [0.62, "62%"],
    [0.9949, "99%"],
    [0.995, ">99%"],
  ])("%s -> %s", (p, shown) => expect(formatPercent(p)).toBe(shown));

  it("never shows 0% or 100% for an open bill", () => {
    for (let i = 1; i < 1000; i++) expect(formatPercent(i / 1000)).not.toMatch(/^(0|100)%$/);
  });

  it("clamps the number used for tiers the same way", () => {
    expect(wholePercent(0.001)).toBe(1);
    expect(wholePercent(0.999)).toBe(99);
  });
});

describe("naturalFrequency", () => {
  it.each([
    [0.62, "about 3 in 5"],
    [0.5, "about 1 in 2"],
    [0.33, "about 1 in 3"],
    [0.71, "about 7 in 10"],
    [0.04, "about 1 in 25"],
    [0.02, "about 1 in 50"],
    [0.11, "about 1 in 10"],
    [0.97, "about 97 in 100"],
    [0.95, "about 19 in 20"],
    [0.003, "fewer than 1 in 100"],
    [0.996, "more than 99 in 100"],
  ])("%s -> %s", (p, text) => expect(naturalFrequency(p)).toBe(text));

  it("stays within a few points of the percentage shown", () => {
    for (let pct = 1; pct <= 99; pct++) {
      const [n, d] = naturalFrequency(pct / 100)
        .replace("about ", "")
        .split(" in ")
        .map(Number);
      expect(Math.abs((100 * n) / d - pct)).toBeLessThanOrEqual(2.5);
    }
  });
});

describe("formatChange", () => {
  it.each([
    [0.059, "+6 points"],
    [-0.031, "\u22123 points"],
    [0.01, "+1 point"],
    [0.004, "no change"],
  ])("%s -> %s", (c, text) => expect(formatChange(c)).toBe(text));
});

describe("awaitingText", () => {
  it("never calls a bill at the governor's deadline failed", () => {
    const t = awaitingText({ deadline: "governor", deadline_date: "2027-03-29" });
    expect(t.detail).toContain("becomes law without a signature");
    expect(t.headline).not.toMatch(/failed|died|dead|did not pass/i);
    expect(t.detail).toContain("not counted as failed");
    expect(t.detail).toContain("Mar 29, 2027");
  });

  it("names the deadline that passed", () => {
    const t = awaitingText({ deadline: "crossover", deadline_date: "2027-02-09" });
    expect(t.detail).toMatch(/^The crossover deadline \(Feb 9, 2027\) has passed/);
  });
});

describe("session clock text", () => {
  it.each([
    [{ session_day: -20, scheduled_length_days: 46 }, "Session opens in 21 days"],
    [{ session_day: 0, scheduled_length_days: 46 }, "Session opens tomorrow"],
    [{ session_day: 1, scheduled_length_days: 46 }, "Day 1 of 46"],
    [{ session_day: 47, scheduled_length_days: 46 }, "Scheduled session days are over"],
  ])("%o -> %s", (clock, text) => expect(sessionDayText(clock)).toBe(text));

  it.each([
    [12, "in 12 days"],
    [1, "tomorrow"],
    [0, "today"],
    [-3, "passed"],
  ])("countdown %s -> %s", (d, text) => expect(countdownText(d)).toBe(text));
});

it("formats an LIS date without shifting the day", () => {
  expect(formatDate("2027-01-13")).toBe("Jan 13, 2027");
});
