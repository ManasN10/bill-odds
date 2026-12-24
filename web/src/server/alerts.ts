// Follows, confirmations, one-click unsubscribe, the daily digest and data-issue reports
// (D-15, D-19). Every function takes its dependencies (database, mailer, analytics, clock) as
// arguments, so the tests run the real logic against PGlite with fake Resend and PostHog clients.
//
// Privacy (invariant 8): the database holds an address, the bills it follows and hashes of its
// tokens. Logs never carry an address or a token (log.ts refuses them); analytics gets only the
// visitor's anonymous id. Responses are the same whether or not an address is already signed up.
import "server-only";
import { z } from "zod";
import { type Digest, digest as digestSchema, status as statusSchema } from "@/lib/contract";
import type { ServerAnalytics } from "./analytics";
import type { Db, Queryable } from "./db";
import { type LogFields, logEvent } from "./log";
import { type Email, MailError, type Mailer } from "./mailer";
import { confirmationEmail, digestEmail } from "./templates";
import { plausibleToken, randomToken, saltedHash, sha256, unsubscribeToken } from "./tokens";

export const LIMITS = {
  subscribePerIpHour: 10,
  subscribePerEmailDay: 3,
  reportsPerIpHour: 5,
  maxFollows: 50,
  confirmHours: 48,
  dailyCap: 100, // Resend's free tier, confirmations included (D-15)
  // Confirmations may use only part of the day's cap, so sign-ups (a stranger's included) can
  // never use up what the digest needs: before this, ten sign-ups an hour from one address for
  // ten hours stopped every follower's digest that day (the launch audit, D-67).
  confirmationsPerDay: 40,
  warnAt: 80,
  batchSize: 25, // Resend takes up to 100 a call; smaller batches use the last of a day's cap
} as const;

export type Deps = {
  db: Db;
  mailer: Mailer;
  analytics: ServerAnalytics;
  config: { siteUrl: string; tokenSecret: string; hashSalt: string };
  now: () => Date;
  log?: (line: string) => void;
  sleep?: (ms: number) => Promise<void>;
  // Reads a file of the published data tree (status.json, digest/{date}.json); null if missing.
  readData?: (rel: string) => Promise<unknown | null>;
};

export type Result = { status: number; body: Record<string, unknown> };
const OK: Result = { status: 200, body: { ok: true } };

const billNumber = z.string().regex(/^(HB|SB)[1-9][0-9]*$/);
const subscribeInput = z.object({
  email: z.email().max(254),
  follows: z.array(z.object({ kind: z.literal("bill"), key: billNumber })).min(1).max(LIMITS.maxFollows),
  website: z.string().max(200).optional(), // the honeypot: people never see it, bots fill it in
  distinct_id: z.string().regex(/^[A-Za-z0-9-]{1,64}$/).optional(),
  variant: z.enum(["control", "test"]).optional(),
});
const reportInput = z.object({
  bill_number: billNumber.nullable(),
  category: z.enum(["status", "outcome", "patron", "text", "other"]),
  message: z.string().trim().min(5).max(2000),
  // A path on this site only: no origin, no query string, so no token can arrive this way.
  page_url: z.string().max(300).regex(/^\/(?!\/)[A-Za-z0-9/_-]*$/),
  website: z.string().max(200).optional(),
});

function log(d: Deps, event: string, fields: LogFields = {}) {
  logEvent(event, fields, d.log);
}

function utcDay(t: Date): string {
  return t.toISOString().slice(0, 10);
}

// Fixed-window counter in Postgres: true while the bucket is within its limit.
export async function allow(q: Queryable, bucket: string, windowSeconds: number, limit: number, now: Date): Promise<boolean> {
  const start = new Date(Math.floor(now.getTime() / (windowSeconds * 1000)) * windowSeconds * 1000);
  const [r] = await q.query<{ hits: number }>(
    `INSERT INTO rate_limits (bucket, window_start, hits) VALUES ($1, $2, 1)
     ON CONFLICT (bucket, window_start) DO UPDATE SET hits = rate_limits.hits + 1 RETURNING hits`,
    [bucket, start.toISOString()],
  );
  return r.hits <= limit;
}

const CONFIRM_KEY = "confirm-"; // the Idempotency-Key prefix of every confirmation email

// The rate-limit bucket of a client address: the address itself for IPv4, its /64 for IPv6, so
// one connection's many IPv6 addresses count as one client.
export function ipBucket(ip: string): string {
  if (!ip.includes(":")) return ip;
  const head = ip.split("::")[0].split(":");
  return (head.length >= 4 ? head.slice(0, 4) : [...head, ...Array(4 - head.length).fill("0")]).join(":").toLowerCase() + "::/64";
}

// Reserve n emails of today's cap under an Idempotency-Key. A key reserved before (a retry) is
// not counted again. The table lock makes two runs at once see each other's reservations.
export async function reserve(d: Deps, key: string, n: number): Promise<boolean> {
  const day = utcDay(d.now());
  const r = await d.db.transaction(async (q) => {
    await q.query("LOCK TABLE email_volume IN SHARE ROW EXCLUSIVE MODE");
    if ((await q.query("SELECT 1 FROM email_volume WHERE key = $1", [key])).length) return { ok: true, total: -1 };
    const [{ total }] = await q.query<{ total: number }>(
      "SELECT coalesce(sum(n), 0)::int AS total FROM email_volume WHERE day = $1",
      [day],
    );
    if (total + n > LIMITS.dailyCap) return { ok: false, total };
    if (key.startsWith(CONFIRM_KEY)) {
      const [{ confirms }] = await q.query<{ confirms: number }>(
        "SELECT coalesce(sum(n), 0)::int AS confirms FROM email_volume WHERE day = $1 AND starts_with(key, $2)",
        [day, CONFIRM_KEY],
      );
      if (confirms + n > LIMITS.confirmationsPerDay) return { ok: false, total };
    }
    await q.query("INSERT INTO email_volume (day, key, n) VALUES ($1, $2, $3)", [day, key, n]);
    return { ok: true, total: total + n };
  });
  if (!r.ok) log(d, "email_cap_reached", { day, total: r.total, wanted: n });
  else if (r.total >= LIMITS.warnAt) log(d, "email_volume_warning", { day, total: r.total, cap: LIMITS.dailyCap });
  if (r.ok && r.total >= 0) log(d, "email_volume", { day, total: r.total });
  return r.ok;
}

// One retry with the same key after a timeout or a server error: Resend answers a repeated key
// with the first result, so the retry cannot send twice.
async function withRetry<T>(d: Deps, send: () => Promise<T>): Promise<T> {
  try {
    return await send();
  } catch (e) {
    if (!(e instanceof MailError) || !e.retryable) throw e;
    await (d.sleep ?? ((ms) => new Promise((r) => setTimeout(r, ms))))(1_000);
    return send();
  }
}

function links(d: Deps, id: string | number, nonce: string) {
  const token = unsubscribeToken(d.config.tokenSecret, id, nonce);
  return { token, url: `${d.config.siteUrl}/api/unsubscribe?token=${token}` };
}

// ------------------------------------------------------------------ sign-up
export async function subscribe(d: Deps, body: unknown, ip: string): Promise<Result> {
  const parsed = subscribeInput.safeParse(body);
  if (!parsed.success) return { status: 400, body: { ok: false, reason: "invalid" } };
  const input = parsed.data;
  if (input.website) {
    log(d, "subscribe_honeypot");
    return OK;
  }
  const now = d.now();
  const salt = d.config.hashSalt;
  await pruneRateLimits(d.db, now);
  if (!(await allow(d.db, `subscribe:ip:${saltedHash(salt, "ip", ipBucket(ip))}`, 3600, LIMITS.subscribePerIpHour, now))) {
    log(d, "subscribe_rate_limited", { by: "ip" });
    return { status: 429, body: { ok: false, reason: "rate_limited" } };
  }
  const email = input.email.trim();
  if (!(await allow(d.db, `subscribe:email:${saltedHash(salt, "email", email)}`, 86400, LIMITS.subscribePerEmailDay, now))) {
    log(d, "subscribe_rate_limited", { by: "address" });
    return OK; // the same answer as a success: nothing tells a stranger the address is known
  }
  const token = randomToken();
  const tokenHash = sha256(token);
  const expires = new Date(now.getTime() + LIMITS.confirmHours * 3600_000).toISOString();
  const keys = [...new Set(input.follows.map((f) => f.key))].sort();
  const sub = await d.db.transaction(async (q) => {
    // Insert first, doing nothing if the address exists: two sign-ups at once for a new address
    // then never hit the unique key (whose error message would carry the address into logs).
    let nonce = randomToken();
    const [created] = await q.query<{ id: string }>(
      `INSERT INTO subscribers (email, status, confirm_token_hash, confirm_expires_at, unsubscribe_nonce,
                                unsubscribe_token_hash, experiment_variant, analytics_distinct_id)
       VALUES ($1, 'pending', $2, $3, $4, $5, $6, $7) ON CONFLICT (email) DO NOTHING RETURNING id::text`,
      [email, tokenHash, expires, nonce, `unset:${tokenHash}`, input.variant ?? null, input.distinct_id ?? null],
    );
    const [found] = created
      ? [undefined]
      : await q.query<{ id: string; status: string; unsubscribe_nonce: string }>(
          "SELECT id::text, status, unsubscribe_nonce FROM subscribers WHERE email = $1 FOR UPDATE",
          [email],
        );
    let id: string;
    if (created) {
      ({ id } = created);
      await q.query("UPDATE subscribers SET unsubscribe_token_hash = $2 WHERE id = $1", [id, sha256(links(d, id, nonce).token)]);
    } else if (found!.status === "unsubscribed") {
      // Coming back: new unsubscribe links, and nothing is sent until the address confirms.
      ({ id } = found!);
      nonce = randomToken();
      await q.query(
        `UPDATE subscribers SET status = 'pending', confirm_token_hash = $2, confirm_expires_at = $3,
           unsubscribe_nonce = $4, unsubscribe_token_hash = $5, unsubscribed_at = NULL,
           experiment_variant = coalesce($6, experiment_variant),
           analytics_distinct_id = coalesce($7, analytics_distinct_id)
         WHERE id = $1`,
        [id, tokenHash, expires, nonce, sha256(links(d, id, nonce).token), input.variant ?? null, input.distinct_id ?? null],
      );
    } else {
      ({ id, unsubscribe_nonce: nonce } = found!);
      await q.query("UPDATE subscribers SET confirm_token_hash = $2, confirm_expires_at = $3 WHERE id = $1", [id, tokenHash, expires]);
    }
    for (const key of keys) {
      await q.query("INSERT INTO follows (subscriber_id, kind, key) VALUES ($1, 'bill', $2) ON CONFLICT DO NOTHING", [id, key]);
    }
    return { id, nonce };
  });
  const sendKey = `${CONFIRM_KEY}${sub.id}-${tokenHash.slice(0, 16)}`;
  if (!(await reserve(d, sendKey, 1))) return { status: 503, body: { ok: false, reason: "busy" } };
  const mail = confirmationEmail(email, {
    confirmUrl: `${d.config.siteUrl}/confirm?token=${token}`,
    unsubscribeUrl: links(d, sub.id, sub.nonce).url,
    bills: keys,
  });
  try {
    await withRetry(d, () => d.mailer.send(mail, sendKey));
  } catch (e) {
    log(d, "confirmation_failed", { kind: e instanceof MailError ? e.kind : "error", status: e instanceof MailError ? e.status : null });
    return { status: 502, body: { ok: false, reason: "send_failed" } };
  }
  log(d, "confirmation_sent", { n_follows: keys.length });
  return OK;
}

// ------------------------------------------------------------------ confirmation
export type ConfirmState = "confirmed" | "expired" | "invalid";

export async function confirm(d: Deps, token: unknown): Promise<ConfirmState> {
  if (!plausibleToken(token)) return "invalid";
  const now = d.now();
  const r = await d.db.transaction(async (q) => {
    const [s] = await q.query<{ id: string; expires: string; variant: string | null; distinct_id: string | null }>(
      `SELECT id::text, confirm_expires_at AS expires, experiment_variant AS variant, analytics_distinct_id AS distinct_id
       FROM subscribers WHERE confirm_token_hash = $1 FOR UPDATE`,
      [sha256(token)],
    );
    if (!s) return { state: "invalid" as const };
    if (new Date(s.expires).getTime() < now.getTime()) return { state: "expired" as const };
    // A used link stops working: the hash is cleared in the same transaction.
    await q.query(
      // the visitor id is read once, for the follow_confirmed event below, then dropped, so the
      // database never keeps a link from an address to its usage statistics (the launch audit)
      `UPDATE subscribers SET status = 'active', confirmed_at = coalesce(confirmed_at, $2),
         confirm_token_hash = NULL, confirm_expires_at = NULL, analytics_distinct_id = NULL WHERE id = $1`,
      [s.id, now.toISOString()],
    );
    await q.query("UPDATE follows SET confirmed_at = $2 WHERE subscriber_id = $1 AND confirmed_at IS NULL", [s.id, now.toISOString()]);
    const [{ n }] = await q.query<{ n: number }>(
      "SELECT count(*)::int AS n FROM follows WHERE subscriber_id = $1 AND confirmed_at IS NOT NULL",
      [s.id],
    );
    return { state: "confirmed" as const, n, variant: s.variant, distinctId: s.distinct_id };
  });
  log(d, "confirm", { state: r.state });
  if (r.state === "confirmed") {
    const variant = r.variant === "control" || r.variant === "test" ? r.variant : null;
    await d.analytics.capture("follow_confirmed", r.distinctId, { variant, n_follows: r.n });
  }
  return r.state;
}

// ------------------------------------------------------------------ unsubscribe
// Immediate, for any POST with a valid token (RFC 8058). The answer is the same for an unknown
// token. Follows are deleted; the address stays, marked unsubscribed, so nothing pending sends.
export async function unsubscribe(d: Deps, token: unknown): Promise<void> {
  if (!plausibleToken(token)) {
    log(d, "unsubscribe", { found: false });
    return;
  }
  const now = d.now().toISOString();
  const found = await d.db.transaction(async (q) => {
    const rows = await q.query<{ id: string }>(
      `UPDATE subscribers SET status = 'unsubscribed', unsubscribed_at = coalesce(unsubscribed_at, $2),
         confirm_token_hash = NULL, confirm_expires_at = NULL, analytics_distinct_id = NULL
       WHERE unsubscribe_token_hash = $1 RETURNING id::text`,
      [sha256(token), now],
    );
    for (const { id } of rows) {
      await q.query("DELETE FROM follows WHERE subscriber_id = $1", [id]);
      await q.query("UPDATE sends SET status = 'skipped' WHERE subscriber_id = $1 AND status = 'pending'", [id]);
    }
    return rows.length > 0;
  });
  log(d, "unsubscribe", { found });
}

// ------------------------------------------------------------------ the daily digest
// Rate-limit counters are kept two days at most (the privacy page says so). Pruned on every
// sign-up and by the daily digest run.
async function pruneRateLimits(db: Db, now: Date): Promise<void> {
  await db.query("DELETE FROM rate_limits WHERE window_start < $1", [new Date(now.getTime() - 2 * 86400_000).toISOString()]);
  // A sign-up never confirmed is deleted a week after its link expired, with its follows (the
  // tables cascade): the address may be a stranger's, typed by someone else (the launch audit).
  await db.query("DELETE FROM subscribers WHERE status = 'pending' AND confirm_expires_at < $1", [
    new Date(now.getTime() - UNCONFIRMED_DAYS * 86400_000).toISOString(),
  ]);
}

const UNCONFIRMED_DAYS = 7;

const PENDING_DAYS = 3;

export async function sendDigest(d: Deps): Promise<Result> {
  if (!d.readData) throw new Error("sendDigest needs readData");
  const now = d.now();
  // The daily run also prunes, so the two-day limit holds on days nobody signs up.
  await pruneRateLimits(d.db, now);
  const st = statusSchema.safeParse(await d.readData("status.json"));
  if (!st.success) {
    log(d, "digest_refused", { reason: "no_status" });
    return { status: 503, body: { ok: false, reason: "no_status" } };
  }
  const age = (now.getTime() - Date.parse(st.data.generated_at_utc)) / 60_000;
  if (age > st.data.stale_after_minutes) {
    // Invariant 9: stale data stops publishing, and an email is publishing.
    log(d, "digest_refused", { reason: "stale", age_minutes: Math.floor(age) });
    return { status: 503, body: { ok: false, reason: "stale" } };
  }
  const date = st.data.data_through_date;
  const raw = await d.readData(`digest/${date}.json`);
  if (raw === null) {
    log(d, "digest_none", { date });
    return { status: 200, body: { ok: true, date, sent: 0, reason: "no_digest" } };
  }
  const dg: Digest = digestSchema.parse(raw);
  if (dg.digest_date !== date) {
    log(d, "digest_refused", { reason: "date_mismatch", date });
    return { status: 503, body: { ok: false, reason: "date_mismatch" } };
  }
  const byBill = new Map(dg.items.map((i) => [i.bill_number, i]));

  // 1. Fix today's batches once. A subscriber who already has a row for the date gets no other.
  await d.db.transaction(async (q) => {
    await q.query("LOCK TABLE sends IN SHARE ROW EXCLUSIVE MODE");
    const due = await q.query<{ id: string; keys: string[] }>(
      `SELECT s.id::text, array_agg(f.key ORDER BY f.key) AS keys
       FROM subscribers s JOIN follows f ON f.subscriber_id = s.id
       WHERE s.status = 'active' AND f.kind = 'bill' AND f.confirmed_at IS NOT NULL AND f.key = ANY($1)
         AND NOT EXISTS (SELECT 1 FROM sends x WHERE x.subscriber_id = s.id AND x.digest_date = $2)
       GROUP BY s.id ORDER BY s.id`,
      [[...byBill.keys()], date],
    );
    const [{ start }] = await q.query<{ start: number }>(
      "SELECT coalesce(max(batch_no), 0)::int AS start FROM sends WHERE digest_date = $1",
      [date],
    );
    for (const [i, s] of due.entries()) {
      // The items are stored as they were, so a retry sends exactly the same email.
      const items = s.keys.map((k) => byBill.get(k)).filter(Boolean);
      await q.query(
        "INSERT INTO sends (subscriber_id, digest_date, batch_no, items, status) VALUES ($1, $2, $3, $4, 'pending')",
        [s.id, date, start + 1 + Math.floor(i / LIMITS.batchSize), JSON.stringify(items)],
      );
    }
  });

  // 2. Send every pending batch: today's new ones, and any a failed run or the daily cap left
  // behind in the last PENDING_DAYS days (each under its own date and key, with the items fixed
  // when it was batched). Older ones are news no longer worth sending and are skipped.
  const earliest = new Date(Date.parse(`${date}T00:00:00Z`) - PENDING_DAYS * 86400_000).toISOString().slice(0, 10);
  await d.db.query("UPDATE sends SET status = 'skipped' WHERE status = 'pending' AND digest_date < $1", [earliest]);
  const batches = await d.db.query<{ day: string; b: number }>(
    `SELECT DISTINCT to_char(digest_date, 'YYYY-MM-DD') AS day, batch_no AS b FROM sends
     WHERE status = 'pending' AND digest_date <= $1 ORDER BY day, b`,
    [date],
  );
  let sent = 0;
  let failed = 0;
  let deferred = 0;
  for (const { day, b } of batches) {
    const rows = await d.db.query<{ id: string; items: Digest["items"]; email: string; status: string; nonce: string }>(
      `SELECT x.subscriber_id::text AS id, x.items, s.email::text AS email, s.status, s.unsubscribe_nonce AS nonce
       FROM sends x JOIN subscribers s ON s.id = x.subscriber_id
       WHERE x.digest_date = $1 AND x.batch_no = $2 AND x.status = 'pending' ORDER BY x.subscriber_id`,
      [day, b],
    );
    const active = rows.filter((r) => r.status === "active");
    for (const r of rows.filter((r) => r.status !== "active")) {
      await d.db.query("UPDATE sends SET status = 'skipped' WHERE subscriber_id = $1 AND digest_date = $2", [r.id, day]);
    }
    if (!active.length) continue;
    const key = `digest-${day}-${b}`;
    if (!(await reserve(d, key, active.length))) {
      deferred += active.length; // stays pending; the next run sends it if the cap allows
      break;
    }
    const emails: Email[] = active.map((r) =>
      digestEmail(r.email, {
        siteUrl: d.config.siteUrl,
        digestDate: day,
        items: typeof r.items === "string" ? JSON.parse(r.items) : r.items,
        unsubscribeUrl: links(d, r.id, r.nonce).url,
      }),
    );
    try {
      const { ids } = await withRetry(d, () => d.mailer.batch(emails, key));
      for (const [i, r] of active.entries()) {
        await d.db.query(
          "UPDATE sends SET status = 'sent', resend_id = $3, sent_at = $4 WHERE subscriber_id = $1 AND digest_date = $2",
          [r.id, day, ids[i] ?? null, now.toISOString()],
        );
      }
      sent += active.length;
      log(d, "digest_batch_sent", { date: day, batch: b, n: active.length });
    } catch (e) {
      // Left pending under the same key: the next run retries it and cannot send twice.
      failed += active.length;
      log(d, "digest_batch_failed", { date: day, batch: b, n: active.length, kind: e instanceof MailError ? e.kind : "error" });
    }
  }
  log(d, "digest_done", { date, sent, failed, deferred });
  return { status: failed ? 502 : 200, body: { ok: failed === 0, date, sent, failed, deferred } };
}

// ------------------------------------------------------------------ data-issue reports
export async function reportError(d: Pick<Deps, "db" | "now" | "log"> & { config: { hashSalt: string } }, body: unknown, ip: string): Promise<Result> {
  const parsed = reportInput.safeParse(body);
  if (!parsed.success) return { status: 400, body: { ok: false, reason: "invalid" } };
  const r = parsed.data;
  const dd = d as Deps;
  if (r.website) {
    log(dd, "report_honeypot");
    return OK;
  }
  if (!(await allow(d.db, `report:ip:${saltedHash(d.config.hashSalt, "ip", ip)}`, 3600, LIMITS.reportsPerIpHour, d.now()))) {
    log(dd, "report_rate_limited");
    return { status: 429, body: { ok: false, reason: "rate_limited" } };
  }
  await d.db.query("INSERT INTO error_reports (bill_number, category, message, page_url) VALUES ($1, $2, $3, $4)", [
    r.bill_number,
    r.category,
    r.message,
    r.page_url,
  ]);
  log(dd, "report_saved", { category: r.category });
  return OK;
}
