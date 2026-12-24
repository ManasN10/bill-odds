// The note for bills awaiting a committee referral (D-61) shows only for open first-stage bills
// with no committee.
import { describe, expect, it } from "vitest";
import { awaitingReferral, REFERRAL_PENDING_TEXT } from "./referral";

const committee = { name: "Courts of Justice", chamber: "House" as const };

describe("awaitingReferral", () => {
  it("is true for an open bill at its first stage with no committee", () => {
    expect(awaitingReferral({ status: "open", stage: 0, committee: null })).toBe(true);
  });
  it("is false once a committee is assigned, after the first stage, or once decided", () => {
    expect(awaitingReferral({ status: "open", stage: 0, committee })).toBe(false);
    expect(awaitingReferral({ status: "open", stage: 1, committee: null })).toBe(false);
    expect(awaitingReferral({ status: "failed", stage: 0, committee: null })).toBe(false);
  });
  it("says plainly what the forecast leaves out", () => {
    expect(REFERRAL_PENDING_TEXT).toMatch(/^Not assigned yet\./);
    expect(REFERRAL_PENDING_TEXT).toContain("does not use any committee information");
  });
});
