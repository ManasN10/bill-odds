// Which server features are on, from environment variables only (invariant 8: secrets never live
// in the repo). With nothing set, every endpoint answers "not available" and stores nothing, and
// the site looks exactly as it did before alerts existed.
//
// Email alerts need all of these, plus ALERTS_SENDING=on, which stays off until the sending
// domain is authenticated (SPF, DKIM and DMARC; D-16):
//   DATABASE_URL     Neon Postgres connection string
//   RESEND_API_KEY   Resend API key
//   EMAIL_FROM       "Bill Odds <alerts@...>" on the authenticated domain
//   SITE_URL         https://... the public origin, for links in emails
//   TOKEN_SECRET     at least 32 characters; signs the unsubscribe links
//   HASH_SALT        at least 16 characters; salts the IP and address hashes used by rate limits
//   CRON_SECRET      the Bearer token digest.yml sends
// Data-issue reports need only DATABASE_URL and HASH_SALT, plus ERROR_REPORTS=on.
// The browser learns whether to send anything from NEXT_PUBLIC_ALERTS and
// NEXT_PUBLIC_ERROR_REPORTS (both "on" or unset), which are fixed when the site is built.
import "server-only";

export type AlertsConfig = {
  databaseUrl: string;
  resendApiKey: string;
  emailFrom: string;
  siteUrl: string;
  tokenSecret: string;
  hashSalt: string;
  cronSecret: string;
  posthogKey: string | null;
  posthogHost: string;
};

export type ReportsConfig = { databaseUrl: string; hashSalt: string };

type Env = Record<string, string | undefined>;

function long(v: string | undefined, min: number): string | null {
  return v && v.length >= min ? v : null;
}

export function alertsConfig(env: Env = process.env): AlertsConfig | null {
  if (env.ALERTS_SENDING !== "on") return null;
  const siteUrl = env.SITE_URL?.replace(/\/+$/, "");
  const c = {
    databaseUrl: env.DATABASE_URL,
    resendApiKey: env.RESEND_API_KEY,
    emailFrom: env.EMAIL_FROM,
    siteUrl: siteUrl?.startsWith("https://") ? siteUrl : undefined,
    tokenSecret: long(env.TOKEN_SECRET, 32),
    hashSalt: long(env.HASH_SALT, 16),
    cronSecret: long(env.CRON_SECRET, 32),
  };
  if (Object.values(c).some((v) => !v)) return null;
  return {
    ...(c as Omit<AlertsConfig, "posthogKey" | "posthogHost">),
    posthogKey: env.POSTHOG_KEY || null,
    posthogHost: env.POSTHOG_HOST || "https://us.i.posthog.com",
  };
}

export function reportsConfig(env: Env = process.env): ReportsConfig | null {
  const hashSalt = long(env.HASH_SALT, 16);
  if (env.ERROR_REPORTS !== "on" || !env.DATABASE_URL || !hashSalt) return null;
  return { databaseUrl: env.DATABASE_URL, hashSalt };
}
