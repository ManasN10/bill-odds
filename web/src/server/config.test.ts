// The switches: with no keys set, nothing is on.
import { describe, expect, it } from "vitest";
import { alertsConfig, reportsConfig } from "./config";

const FULL = {
  ALERTS_SENDING: "on",
  DATABASE_URL: "postgres://u:p@h/db",
  RESEND_API_KEY: "re_x",
  EMAIL_FROM: "Bill Odds <alerts@example.org>",
  SITE_URL: "https://bills.example.org/",
  TOKEN_SECRET: "t".repeat(32),
  HASH_SALT: "h".repeat(16),
  CRON_SECRET: "c".repeat(32),
};

describe("alertsConfig", () => {
  it("is off with no environment, and off until the sending flag is on", () => {
    expect(alertsConfig({})).toBeNull();
    expect(alertsConfig({ ...FULL, ALERTS_SENDING: undefined })).toBeNull();
    expect(alertsConfig({ ...FULL, ALERTS_SENDING: "true" })).toBeNull();
  });
  it("needs every key, long secrets and an https site", () => {
    for (const k of Object.keys(FULL)) expect(alertsConfig({ ...FULL, [k]: undefined })).toBeNull();
    expect(alertsConfig({ ...FULL, TOKEN_SECRET: "short" })).toBeNull();
    expect(alertsConfig({ ...FULL, SITE_URL: "http://bills.example.org" })).toBeNull();
    expect(alertsConfig(FULL)).toMatchObject({ siteUrl: "https://bills.example.org", posthogKey: null });
  });
});

describe("reportsConfig", () => {
  it("needs its own flag, the database and the salt", () => {
    expect(reportsConfig({})).toBeNull();
    expect(reportsConfig({ ...FULL })).toBeNull();
    expect(reportsConfig({ ...FULL, ERROR_REPORTS: "on" })).toEqual({ databaseUrl: FULL.DATABASE_URL, hashSalt: FULL.HASH_SALT });
  });
});
