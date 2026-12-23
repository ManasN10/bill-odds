import { expect, it } from "vitest";
import { dataIssueMailto, submitDataIssue, submitFollow } from "./submit";

it("sends nothing until the Phase 5 endpoints exist, and says so", async () => {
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
