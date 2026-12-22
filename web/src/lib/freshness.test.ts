import { describe, expect, it } from "vitest";
import { ageText, freshness } from "./freshness";

const AT = "2026-12-21T12:00:00Z";
const at = (minutes: number) => Date.parse(AT) + minutes * 60_000;

describe("freshness", () => {
  it("words the age in the largest whole unit", () => {
    expect(ageText(0)).toBe("just now");
    expect(ageText(1)).toBe("1 minute ago");
    expect(ageText(59)).toBe("59 minutes ago");
    expect(ageText(61)).toBe("1 hour ago");
    expect(ageText(47 * 60 + 59)).toBe("47 hours ago");
    expect(ageText(48 * 60)).toBe("2 days ago");
  });

  it("is stale only once the age passes the threshold", () => {
    expect(freshness(AT, 1560, at(1560)).isStale).toBe(false);
    expect(freshness(AT, 1560, at(1561)).isStale).toBe(true);
    expect(freshness(AT, 1560, at(5)).label).toBe("Updated 5 minutes ago");
  });

  it("never shows a negative age when the reader's clock is behind", () => {
    const f = freshness(AT, 1560, at(-3));
    expect(f.ageMinutes).toBe(0);
    expect(f.label).toBe("Updated just now");
  });
});
