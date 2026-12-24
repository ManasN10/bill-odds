import { describe, expect, it } from "vitest";
import { posthogServer } from "./analytics";

describe("server analytics", () => {
  it("sends one anonymous event with no IP and no person profile", async () => {
    const calls: { url: string; body: Record<string, unknown> }[] = [];
    const fake = (async (url: string, init: RequestInit) => {
      calls.push({ url, body: JSON.parse(String(init.body)) });
      return new Response("{}");
    }) as unknown as typeof fetch;
    await posthogServer("phc_test", "https://eu.i.posthog.com", fake).capture("follow_confirmed", "anon-1", {
      n_follows: 1,
      variant: "control",
    });
    expect(calls).toHaveLength(1);
    const props = calls[0].body.properties as Record<string, unknown>;
    expect(calls[0].body.distinct_id).toBe("anon-1");
    expect(props.$ip).toBeNull();
    expect(props.$process_person_profile).toBe(false);
  });

  it("sends nothing without a distinct id, and never throws", async () => {
    let n = 0;
    const failing = (async () => {
      n += 1;
      throw new Error("network down");
    }) as unknown as typeof fetch;
    const ph = posthogServer("phc_test", "https://eu.i.posthog.com", failing);
    await ph.capture("follow_confirmed", null, { n_follows: 1, variant: "control" });
    expect(n).toBe(0);
    await expect(ph.capture("follow_confirmed", "anon-1", { n_follows: 1, variant: "control" })).resolves.toBeUndefined();
  });
});
