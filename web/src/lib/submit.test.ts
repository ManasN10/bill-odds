import { describe, expect, it } from "vitest";
import { dataIssueMailto, submitDataIssue, submitFollow } from "./submit";

it("sends nothing while the forms are switched off, and says so", async () => {
  expect(await submitFollow({ email: "a@example.org", billNumber: "HB1" })).toEqual({ ok: false, reason: "not_available" });
  expect(await submitDataIssue({ billNumber: "HB1", message: "The patron is wrong." })).toEqual({
    ok: false,
    reason: "not_available",
  });
});

it("checks the input first", async () => {
  expect(await submitFollow({ email: "not an email", billNumber: "HB1" })).toEqual({ ok: false, reason: "invalid" });
  expect(await submitDataIssue({ billNumber: "HB1", message: " " })).toEqual({ ok: false, reason: "invalid" });
});

it("builds an encoded email for a data issue", () => {
  const url = dataIssueMailto("x@example.org", "HB1", "Wrong date & title", "https://example.org/bill/HB1");
  expect(url).toBe(
    "mailto:x@example.org?subject=Data%20issue%3A%20HB1&body=Wrong%20date%20%26%20title%0A%0APage%3A%20https%3A%2F%2Fexample.org%2Fbill%2FHB1",
  );
});

describe("with the forms switched on", () => {
  function fakeFetch(status: number, body: unknown) {
    const calls: { url: string; body: unknown }[] = [];
    const f = (async (url: string, init: RequestInit) => {
      calls.push({ url, body: JSON.parse(init.body as string) });
      return new Response(JSON.stringify(body), { status });
    }) as unknown as typeof fetch;
    return { f, calls };
  }

  it("posts a follow and reads the answer", async () => {
    const { f, calls } = fakeFetch(200, { ok: true });
    expect(await submitFollow({ email: " a@example.org ", billNumber: "HB1", website: "" }, { enabled: true, fetchImpl: f })).toEqual({ ok: true });
    expect(calls).toEqual([{ url: "/api/subscribe", body: { email: "a@example.org", follows: [{ kind: "bill", key: "HB1" }] } }]);
    const limited = fakeFetch(429, { ok: false, reason: "rate_limited" });
    expect(await submitFollow({ email: "a@example.org", billNumber: "HB1" }, { enabled: true, fetchImpl: limited.f })).toEqual({
      ok: false,
      reason: "rate_limited",
    });
    const broken = (async () => {
      throw new TypeError("network");
    }) as unknown as typeof fetch;
    expect(await submitFollow({ email: "a@example.org", billNumber: "HB1" }, { enabled: true, fetchImpl: broken })).toEqual({
      ok: false,
      reason: "failed",
    });
  });

  it("posts a report with its category and the page path only", async () => {
    const { f, calls } = fakeFetch(200, { ok: true });
    await submitDataIssue({ billNumber: "HB1", message: "Wrong patron.", category: "patron", pagePath: "/bill/HB1" }, { enabled: true, fetchImpl: f });
    expect(calls[0].body).toEqual({ bill_number: "HB1", category: "patron", message: "Wrong patron.", page_url: "/bill/HB1" });
  });
});
