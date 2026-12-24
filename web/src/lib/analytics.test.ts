// The analytics client (D-14, D-64): off without a key, and what it removes from every event.
import { describe, expect, it } from "vitest";
import { POSTHOG_KEY, enabled, stripUrls, track } from "./analytics";
import { queryType } from "./search";
import type { IndexRow } from "./contract";

describe("analytics", () => {
  it("is off without a PostHog key: track() sends nothing and loads nothing", () => {
    expect(POSTHOG_KEY).toBe("");
    expect(enabled()).toBe(false);
    expect(() => track("scorecard_viewed", {})).not.toThrow();
  });

  it("keeps only the path of every URL and drops any IP", () => {
    expect(
      stripUrls({
        $current_url: "https://bills.example.org/confirm?token=abc#x",
        $referrer: "https://mail.example/inbox?q=someone@example.org",
        $pathname: "/bill/HB1",
        $ip: "203.0.113.1",
        bill_number: "HB1",
      }),
    ).toEqual({
      $current_url: "https://bills.example.org/confirm",
      $referrer: "https://mail.example/inbox",
      $pathname: "/bill/HB1",
      bill_number: "HB1",
    });
  });

  it("cuts the session properties posthog-js adds to every event too", () => {
    // a session that starts on an unsubscribe link carries it in $session_entry_url
    expect(
      stripUrls({
        $session_entry_url: "https://bills.example.org/unsubscribe?token=secret",
        $session_entry_referrer: "https://mail.example/msg?id=1",
        $session_entry_pathname: "/unsubscribe?token=secret",
        $session_entry_host: "bills.example.org",
      }),
    ).toEqual({
      $session_entry_url: "https://bills.example.org/unsubscribe",
      $session_entry_referrer: "https://mail.example/msg",
      $session_entry_pathname: "/unsubscribe",
      $session_entry_host: "bills.example.org",
    });
  });
});

describe("queryType", () => {
  const rows = [{ bill_number: "HB1", patron_name: "Jane Example" } as IndexRow];
  it("classifies a search without keeping its words", () => {
    expect(queryType("hb 12", [])).toBe("bill_number");
    expect(queryType("example", rows)).toBe("patron");
    expect(queryType("retirement", rows)).toBe("keyword");
  });
});
