// Email alerts end to end, locally: the real logic and migrations on PGlite, a fake Resend and a
// fake PostHog. Nothing here touches the network.
import { readFileSync } from "node:fs";
import path from "node:path";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import type { Digest } from "@/lib/contract";
import { type Deps, LIMITS, allow, confirm, ipBucket, reportError, reserve, sendDigest, subscribe, unsubscribe } from "./alerts";
import type { Db } from "./db";
import { FakePostHog, FakeResend, testDb } from "./testing/fakes";

const EXAMPLES = path.resolve(__dirname, "../../../contracts/web/examples");
const statusExample = JSON.parse(readFileSync(path.join(EXAMPLES, "status.json"), "utf8"));
const digestExample: Digest = JSON.parse(readFileSync(path.join(EXAMPLES, "digest.json"), "utf8"));

const NOW = new Date("2027-01-12T23:30:00Z");
const ADDRESS = "Reader.One@example.org";

let db: Db;
let reset: () => Promise<void>;
let mail: FakeResend;
let ph: FakePostHog;
let logs: string[];
let clock: Date;
let data: Record<string, unknown>;

function deps(): Deps {
  return {
    db,
    mailer: mail,
    analytics: ph,
    config: { siteUrl: "https://bills.example.org", tokenSecret: "s".repeat(40), hashSalt: "h".repeat(20) },
    now: () => clock,
    log: (l) => logs.push(l),
    sleep: async () => {},
    readData: async (rel) => (rel in data ? data[rel] : null),
  };
}

const signup = (email = ADDRESS, bills = ["HB1"], extra: object = {}, ip = "203.0.113.7") =>
  subscribe(deps(), { email, follows: bills.map((key) => ({ kind: "bill", key })), ...extra }, ip);

function tokenFrom(url: string, link: RegExp): string {
  const m = url.match(link);
  if (!m) throw new Error("no link");
  return m[1];
}
const confirmToken = (i = -1) => tokenFrom(mail.delivered.at(i)!.email.text, /\/confirm\?token=([A-Za-z0-9_-]+)/);
const unsubToken = (i = -1) => tokenFrom(mail.delivered.at(i)!.email.text, /\/api\/unsubscribe\?token=([A-Za-z0-9_-]+)/);

beforeAll(async () => {
  ({ db, reset } = await testDb());
});
afterAll(async () => {
  await db.close();
});
beforeEach(async () => {
  await reset();
  mail = new FakeResend();
  ph = new FakePostHog();
  logs = [];
  clock = NOW;
  data = {
    "status.json": { ...statusExample, generated_at_utc: "2027-01-12T23:00:00Z", data_through_date: "2027-01-12" },
    "digest/2027-01-12.json": digestExample,
  };
});

describe("sign-up, confirmation, digest and one-click unsubscribe", () => {
  it("works end to end, and the unsubscribe stops the next digest", async () => {
    expect(await signup(ADDRESS, ["HB1", "SB2"], { distinct_id: "anon-123", variant: "test" })).toEqual({ status: 200, body: { ok: true } });
    expect(mail.delivered).toHaveLength(1);
    const c = mail.delivered[0].email;
    expect(c.to).toBe(ADDRESS);
    expect(c.headers["List-Unsubscribe"]).toMatch(/^<https:\/\/bills\.example\.org\/api\/unsubscribe\?token=/);
    expect(c.headers["List-Unsubscribe-Post"]).toBe("List-Unsubscribe=One-Click");
    // Before confirming, the digest sends nothing.
    expect((await sendDigest(deps())).body).toMatchObject({ sent: 0 });

    expect(await confirm(deps(), confirmToken())).toBe("confirmed");
    expect(ph.events).toEqual([{ event: "follow_confirmed", distinctId: "anon-123", properties: { variant: "test", n_follows: 2 } }]);
    // the visitor id has done its one job: no link from the address to usage statistics is kept
    expect(await db.query("SELECT analytics_distinct_id, experiment_variant FROM subscribers")).toEqual([
      { analytics_distinct_id: null, experiment_variant: "test" },
    ]);

    const r = await sendDigest(deps());
    expect(r).toMatchObject({ status: 200, body: { ok: true, date: "2027-01-12", sent: 1 } });
    const digest = mail.delivered[1].email;
    expect(digest.subject).toBe("Bill Odds: 2 bills you follow, Jan 12, 2027");
    expect(digest.text).toContain("HB1: Example short title.\nRecorded on Jan 12, 2027: \u201cExample action.\u201d.");
    expect(digest.text).toContain("Chance of becoming law: 71% (+20 points since the day before). Stage: ");
    expect(digest.text).toContain("On the docket on Jan 13, 2027: Example Committee (House).");
    expect(digest.text).toContain("https://bills.example.org/bill/SB2");
    expect(digest.html).toContain('lang="en"');
    expect(digest.headers["List-Unsubscribe-Post"]).toBe("List-Unsubscribe=One-Click");

    await unsubscribe(deps(), unsubToken());
    const [s] = await db.query<{ status: string }>("SELECT status FROM subscribers");
    expect(s.status).toBe("unsubscribed");
    expect(await db.query("SELECT * FROM follows")).toHaveLength(0);
    data["status.json"] = { ...(data["status.json"] as object), data_through_date: "2027-01-13" };
    data["digest/2027-01-13.json"] = { ...digestExample, digest_date: "2027-01-13" };
    expect((await sendDigest(deps())).body).toMatchObject({ sent: 0 });
    expect(mail.delivered).toHaveLength(2);
  });

  it("sends one digest per address per day, however often it runs", async () => {
    await signup();
    await confirm(deps(), confirmToken());
    await sendDigest(deps());
    await sendDigest(deps());
    expect(mail.delivered.filter((d) => d.key.startsWith("digest-"))).toHaveLength(1);
  });

  it("does not email an address that unsubscribed after its digest was queued", async () => {
    await signup();
    await confirm(deps(), confirmToken());
    mail.failures = ["500", "500"]; // the batch fails twice: the row stays pending
    expect((await sendDigest(deps())).body).toMatchObject({ failed: 1 });
    await unsubscribe(deps(), unsubToken());
    expect((await sendDigest(deps())).body).toMatchObject({ sent: 0 });
    expect(mail.delivered.filter((d) => d.key.startsWith("digest-"))).toHaveLength(0);
  });
});

describe("the same answer whoever signs up", () => {
  it("treats a repeat sign-up like a new one, merges the follows and keeps one row", async () => {
    const first = await signup(ADDRESS, ["HB1"]);
    await confirm(deps(), confirmToken());
    const again = await signup(ADDRESS.toLowerCase(), ["SB2"]);
    expect(again).toEqual(first);
    expect(await db.query("SELECT id FROM subscribers")).toHaveLength(1);
    // The new follow waits for its own confirmation; the old one stays live.
    const follows = await db.query<{ key: string; confirmed: boolean }>(
      "SELECT key, confirmed_at IS NOT NULL AS confirmed FROM follows ORDER BY key",
    );
    expect(follows).toEqual([
      { key: "HB1", confirmed: true },
      { key: "SB2", confirmed: false },
    ]);
  });

  it("answers ok but sends nothing past three sign-ups a day for one address", async () => {
    for (let i = 0; i < 5; i++) expect(await signup(ADDRESS, ["HB1"], {}, `198.51.100.${i}`)).toEqual({ status: 200, body: { ok: true } });
    expect(mail.delivered).toHaveLength(LIMITS.subscribePerEmailDay);
  });

  it("limits sign-ups per connection", async () => {
    for (let i = 0; i < LIMITS.subscribePerIpHour; i++) await signup(`r${i}@example.org`);
    expect(await signup("one.more@example.org")).toEqual({ status: 429, body: { ok: false, reason: "rate_limited" } });
    clock = new Date(NOW.getTime() + 3600_000);
    expect((await signup("one.more@example.org")).status).toBe(200);
  });

  it("answers the honeypot as a success and stores nothing", async () => {
    expect(await signup(ADDRESS, ["HB1"], { website: "http://spam.example" })).toEqual({ status: 200, body: { ok: true } });
    expect(await db.query("SELECT * FROM subscribers")).toHaveLength(0);
    expect(mail.calls).toHaveLength(0);
  });

  it("two sign-ups at once for a new address keep one row and both get the same answer", async () => {
    const [a, b] = await Promise.all([signup(), signup()]);
    expect(a).toEqual(b);
    expect(await db.query("SELECT id FROM subscribers")).toHaveLength(1);
  });

  it("rejects malformed input", async () => {
    expect((await subscribe(deps(), { email: "nope", follows: [{ kind: "bill", key: "HB1" }] }, "x")).status).toBe(400);
    expect((await signup(ADDRESS, ["HJ1"])).status).toBe(400);
    expect((await signup(ADDRESS, Array.from({ length: 51 }, (_, i) => `HB${i + 1}`))).status).toBe(400);
  });
});

describe("tokens", () => {
  it("expires a confirmation link after 48 hours", async () => {
    await signup();
    clock = new Date(NOW.getTime() + 49 * 3600_000);
    expect(await confirm(deps(), confirmToken())).toBe("expired");
    const [s] = await db.query<{ status: string }>("SELECT status FROM subscribers");
    expect(s.status).toBe("pending");
  });

  it("refuses a used or unknown confirmation link, and a new sign-up retires the old link", async () => {
    await signup();
    const old = confirmToken();
    await signup(ADDRESS, ["SB2"]);
    expect(await confirm(deps(), old)).toBe("invalid");
    const t = confirmToken();
    expect(await confirm(deps(), t)).toBe("confirmed");
    expect(await confirm(deps(), t)).toBe("invalid");
    expect(await confirm(deps(), "x".repeat(43))).toBe("invalid");
    expect(await confirm(deps(), "'; DROP TABLE subscribers; --")).toBe("invalid");
    expect(ph.events).toHaveLength(1);
  });

  it("re-subscribing after an unsubscribe issues new links and waits for confirmation", async () => {
    await signup();
    await confirm(deps(), confirmToken());
    const oldUnsub = unsubToken();
    await unsubscribe(deps(), oldUnsub);
    await signup();
    expect(unsubToken()).not.toBe(oldUnsub);
    const [s] = await db.query<{ status: string }>("SELECT status FROM subscribers");
    expect(s.status).toBe("pending");
    await confirm(deps(), confirmToken());
    await unsubscribe(deps(), oldUnsub); // the retired link does nothing
    expect((await db.query<{ status: string }>("SELECT status FROM subscribers"))[0].status).toBe("active");
  });

  it("an unsubscribe is idempotent and an unknown token gets the same answer", async () => {
    await signup();
    await unsubscribe(deps(), unsubToken());
    await unsubscribe(deps(), unsubToken());
    await unsubscribe(deps(), "y".repeat(43));
    expect(logs.filter((l) => l.includes('"unsubscribe"'))).toEqual([
      '{"event":"unsubscribe","found":true}',
      '{"event":"unsubscribe","found":true}',
      '{"event":"unsubscribe","found":false}',
    ]);
  });
});

describe("a timeout cannot email anyone twice, or skip them", () => {
  async function twoReaders() {
    await signup("a@example.org", ["HB1"]);
    await confirm(deps(), confirmToken());
    await signup("b@example.org", ["SB2"]);
    await confirm(deps(), confirmToken());
  }
  const digests = () => mail.delivered.filter((d) => d.key.startsWith("digest-"));

  it("retries a batch that timed out after Resend sent it, under the same key", async () => {
    await twoReaders();
    mail.failures = ["timeout_after_send"];
    expect((await sendDigest(deps())).body).toMatchObject({ sent: 2, failed: 0 });
    expect(mail.calls.filter((k) => k.startsWith("digest-"))).toEqual(["digest-2027-01-12-1", "digest-2027-01-12-1"]);
    expect(digests().map((d) => d.email.to).sort()).toEqual(["a@example.org", "b@example.org"]);
  });

  it("leaves a batch pending when both tries fail, and the next run finishes it once", async () => {
    await twoReaders();
    mail.failures = ["timeout_after_send", "timeout"];
    expect((await sendDigest(deps())).body).toMatchObject({ sent: 0, failed: 2 });
    expect(digests()).toHaveLength(2); // Resend did send them before the timeouts
    expect((await sendDigest(deps())).body).toMatchObject({ sent: 2, failed: 0 });
    expect(digests()).toHaveLength(2); // the same key: nothing new delivered
    const rows = await db.query<{ status: string }>("SELECT status FROM sends");
    expect(rows.map((r) => r.status)).toEqual(["sent", "sent"]);
    // Counted once against the daily cap, though it was attempted three times.
    const [{ n }] = await db.query<{ n: number }>("SELECT sum(n)::int AS n FROM email_volume WHERE key LIKE 'digest-%'");
    expect(n).toBe(2);
  });

  it("a confirmation that times out after sending is retried without a second email", async () => {
    mail.failures = ["timeout_after_send"];
    expect((await signup()).status).toBe(200);
    expect(mail.delivered).toHaveLength(1);
    expect(mail.calls).toHaveLength(2);
  });
});

describe("stale data and the daily cap", () => {
  it("refuses to send when the data is stale", async () => {
    await signup();
    await confirm(deps(), confirmToken());
    clock = new Date(Date.parse("2027-01-12T23:00:00Z") + (statusExample.stale_after_minutes + 1) * 60_000);
    expect(await sendDigest(deps())).toEqual({ status: 503, body: { ok: false, reason: "stale" } });
    expect(await db.query("SELECT * FROM sends")).toHaveLength(0);
  });

  it("refuses a digest file for another day, and sends nothing without one", async () => {
    data["digest/2027-01-12.json"] = { ...digestExample, digest_date: "2027-01-11" };
    expect((await sendDigest(deps())).body).toMatchObject({ reason: "date_mismatch" });
    delete data["digest/2027-01-12.json"];
    expect((await sendDigest(deps())).body).toMatchObject({ sent: 0, reason: "no_digest" });
  });

  it("stops at 100 emails a day, confirmations included, and warns from 80", async () => {
    const d = deps();
    expect(await reserve(d, "k-79", 79)).toBe(true);
    expect(logs.some((l) => l.includes("email_volume_warning"))).toBe(false);
    expect(await reserve(d, "k-1", 1)).toBe(true);
    expect(logs.some((l) => l.includes('"email_volume_warning","day":"2027-01-12","total":80'))).toBe(true);
    expect(await reserve(d, "k-1", 1)).toBe(true); // a retry of the same key is not counted again
    expect(await reserve(d, "k-21", 21)).toBe(false);
    expect(await reserve(d, "k-20", 20)).toBe(true);
    expect(await signup()).toEqual({ status: 503, body: { ok: false, reason: "busy" } });
    expect(mail.calls).toHaveLength(0);
    clock = new Date("2027-01-13T00:00:01Z"); // a new day, a new cap
    expect((await signup()).status).toBe(200);
  });

  it("lets confirmations use only part of the day's cap, so sign-ups cannot block the digest", async () => {
    const d = deps();
    expect(await reserve(d, "confirm-filler", LIMITS.confirmationsPerDay - 1)).toBe(true);
    expect((await signup()).status).toBe(200); // the last confirmation of the day
    expect(await signup("other@example.org")).toEqual({ status: 503, body: { ok: false, reason: "busy" } });
    // the digest still has the rest of the cap
    expect(await reserve(d, "digest-2027-01-12-1", LIMITS.dailyCap - LIMITS.confirmationsPerDay)).toBe(true);
  });

  it("deletes a sign-up never confirmed a week after its link expired, with its follows", async () => {
    await signup(ADDRESS, ["HB1"]);
    await signup("kept@example.org", ["SB2"]);
    await confirm(deps(), confirmToken()); // the last email: kept@example.org's confirmation
    clock = new Date(clock.getTime() + (LIMITS.confirmHours + 6 * 24) * 3600_000); // 6 days after expiry
    await signup("third@example.org", ["HB3"], {}, "198.51.100.1"); // a sign-up prunes
    expect(await db.query("SELECT count(*)::int AS n FROM subscribers")).toEqual([{ n: 3 }]);
    clock = new Date(clock.getTime() + 2 * 24 * 3600_000); // 8 days after the first link expired
    await signup("fourth@example.org", ["HB4"], {}, "198.51.100.2");
    const left = await db.query<{ email: string }>("SELECT email FROM subscribers ORDER BY email");
    expect(left.map((r) => r.email)).toEqual(["fourth@example.org", "kept@example.org", "third@example.org"]);
    expect(await db.query("SELECT key FROM follows ORDER BY key")).toEqual([{ key: "HB3" }, { key: "HB4" }, { key: "SB2" }]);
  });

  it("counts an IPv6 /64 as one client", () => {
    expect(ipBucket("2001:db8:1:2:aaaa::1")).toBe("2001:db8:1:2::/64");
    expect(ipBucket("2001:DB8:1:2:bbbb:cccc:dddd:eeee")).toBe("2001:db8:1:2::/64");
    expect(ipBucket("2001:db8::1")).toBe("2001:db8:0:0::/64");
    expect(ipBucket("203.0.113.7")).toBe("203.0.113.7");
  });

  it("sends a deferred batch the next day even when the next day has its own digest", async () => {
    await signup();
    await confirm(deps(), confirmToken());
    await reserve(deps(), "filler", LIMITS.dailyCap - 1);
    expect((await sendDigest(deps())).body).toMatchObject({ sent: 0, deferred: 1 });
    clock = new Date("2027-01-14T00:10:00Z");
    data["status.json"] = { ...statusExample, generated_at_utc: "2027-01-14T00:05:00Z", data_through_date: "2027-01-13" };
    data["digest/2027-01-13.json"] = { ...digestExample, digest_date: "2027-01-13" };
    expect((await sendDigest(deps())).body).toMatchObject({ sent: 2, deferred: 0 });
    const dates = mail.delivered.slice(-2).map((m) => m.key);
    expect(dates).toEqual(["digest-2027-01-12-1", "digest-2027-01-13-1"]);
  });

  it("defers a digest batch that would pass the cap and sends it the next day", async () => {
    await signup();
    await confirm(deps(), confirmToken());
    await reserve(deps(), "filler", LIMITS.dailyCap - 1); // one confirmation was sent
    expect((await sendDigest(deps())).body).toMatchObject({ sent: 0, deferred: 1 });
    clock = new Date("2027-01-13T00:10:00Z"); // a new UTC day; the same digest is still current
    data["status.json"] = { ...(data["status.json"] as object), generated_at_utc: "2027-01-13T00:05:00Z" };
    expect((await sendDigest(deps())).body).toMatchObject({ sent: 1, deferred: 0 });
  });
});

describe("privacy", () => {
  it("keeps addresses and tokens out of logs, analytics and the stored rows", async () => {
    await signup(ADDRESS, ["HB1"], { distinct_id: "anon-9" });
    const ct = confirmToken();
    await confirm(deps(), ct);
    await sendDigest(deps());
    const ut = unsubToken();
    await unsubscribe(deps(), ut);
    await reportError(deps(), { bill_number: "HB1", category: "patron", message: "The patron is wrong.", page_url: "/bill/HB1" }, "203.0.113.7");
    const secrets = [ADDRESS, ADDRESS.toLowerCase(), ct, ut, "203.0.113.7"];
    const outside = JSON.stringify([logs, ph.events]);
    for (const s of secrets) expect(outside).not.toContain(s);
    // In the database: the address once (subscribers.email), never a token or an IP.
    const dump = JSON.stringify(
      await Promise.all(
        ["subscribers", "follows", "sends", "email_volume", "rate_limits", "error_reports"].map((t) => db.query(`SELECT * FROM ${t}`)),
      ),
    );
    for (const s of [ct, ut, "203.0.113.7"]) expect(dump).not.toContain(s);
    expect(dump.split(ADDRESS).length - 1).toBe(1);
    // Tokens appear only in the links of the emails themselves.
    for (const d of mail.delivered) {
      const urls = d.email.text.match(/https:\/\/\S+/g) ?? [];
      for (const u of urls) if (u.includes("token=")) expect(u).toMatch(/^https:\/\/bills\.example\.org\/(confirm|api\/unsubscribe)\?token=/);
    }
  });

  it("deletes rate-limit counts older than two days on the daily run, even with no sign-ups", async () => {
    await signup();
    expect(await db.query("SELECT * FROM rate_limits")).not.toHaveLength(0);
    clock = new Date(NOW.getTime() + 3 * 86400_000);
    data["status.json"] = { ...statusExample, generated_at_utc: clock.toISOString(), data_through_date: "2027-01-15" };
    await sendDigest(deps());
    expect(await db.query("SELECT * FROM rate_limits")).toHaveLength(0);
  });

  it("the logger refuses an address or a token", async () => {
    const { logEvent } = await import("./log");
    expect(() => logEvent("x", { who: "a@example.org" }, () => {})).toThrow();
    expect(() => logEvent("x", { t: "A".repeat(43) }, () => {})).toThrow();
  });
});

describe("data-issue reports", () => {
  const report = (over: object = {}, ip = "192.0.2.1") =>
    reportError(deps(), { bill_number: "HB1", category: "status", message: "The status is out of date.", page_url: "/bill/HB1", ...over }, ip);

  it("stores a report, with a rate limit and a honeypot", async () => {
    expect(await report()).toEqual({ status: 200, body: { ok: true } });
    expect(await report({ website: "x" })).toEqual({ status: 200, body: { ok: true } });
    expect(await db.query("SELECT bill_number, category, page_url, status FROM error_reports")).toEqual([
      { bill_number: "HB1", category: "status", page_url: "/bill/HB1", status: "new" },
    ]);
    for (let i = 0; i < LIMITS.reportsPerIpHour - 1; i++) await report();
    expect((await report()).status).toBe(429);
  });

  it("accepts only a path on this site and a message of 5 to 2,000 characters", async () => {
    expect((await report({ page_url: "https://evil.example/x" })).status).toBe(400);
    expect((await report({ page_url: "/confirm?token=abc" })).status).toBe(400);
    expect((await report({ page_url: "//evil.example" })).status).toBe(400);
    expect((await report({ message: "x".repeat(2001) })).status).toBe(400);
    expect((await report({ message: "   ok  " })).status).toBe(400);
    expect((await report({ bill_number: "HR1" })).status).toBe(400);
  });
});

it("rate-limit windows are fixed and per bucket", async () => {
  const t = new Date("2027-01-12T10:59:59Z");
  expect(await allow(db, "b", 3600, 1, t)).toBe(true);
  expect(await allow(db, "b", 3600, 1, t)).toBe(false);
  expect(await allow(db, "other", 3600, 1, t)).toBe(true);
  expect(await allow(db, "b", 3600, 1, new Date("2027-01-12T11:00:00Z"))).toBe(true);
});

it("stores exactly the columns the privacy page describes", async () => {
  // Adding a column here means updating app/privacy/page.tsx in the same change (invariant 8).
  const cols = await db.query<{ t: string; c: string }>(
    `SELECT table_name AS t, string_agg(column_name, ',' ORDER BY column_name) AS c
     FROM information_schema.columns WHERE table_schema = 'public' GROUP BY table_name ORDER BY table_name`,
  );
  expect(Object.fromEntries(cols.map((r) => [r.t, r.c.split(",")]))).toEqual({
    email_volume: ["created_at", "day", "key", "n"],
    error_reports: ["bill_number", "category", "created_at", "id", "message", "page_url", "status"],
    follows: ["confirmed_at", "created_at", "key", "kind", "subscriber_id"],
    rate_limits: ["bucket", "hits", "window_start"],
    sends: ["batch_no", "created_at", "digest_date", "items", "resend_id", "sent_at", "status", "subscriber_id"],
    subscribers: [
      "analytics_distinct_id",
      "confirm_expires_at",
      "confirm_token_hash",
      "confirmed_at",
      "created_at",
      "email",
      "experiment_variant",
      "id",
      "status",
      "unsubscribe_nonce",
      "unsubscribe_token_hash",
      "unsubscribed_at",
    ],
  });
});
