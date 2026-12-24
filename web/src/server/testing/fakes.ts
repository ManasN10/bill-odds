// Test stand-ins: Postgres (PGlite, the real Postgres engine compiled to WebAssembly, with the real
// migrations), a fake Resend that honours Idempotency-Key the way Resend does, and a fake PostHog.
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { PGlite } from "@electric-sql/pglite";
import { citext } from "@electric-sql/pglite/contrib/citext";
import type { EventMap, EventName } from "@/lib/analytics";
import type { ServerAnalytics } from "../analytics";
import type { Db, Queryable, Row } from "../db";
import { type Email, MailError, type Mailer } from "../mailer";

const MIGRATIONS = path.resolve(__dirname, "../../../db/migrations");

export async function testDb(): Promise<{ db: Db; reset: () => Promise<void>; pg: PGlite }> {
  const pg = await PGlite.create({ extensions: { citext } });
  for (const f of readdirSync(MIGRATIONS).filter((f) => f.endsWith(".sql")).sort()) {
    await pg.exec(readFileSync(path.join(MIGRATIONS, f), "utf8"));
  }
  const wrap = (q: { query: PGlite["query"] }): Queryable => ({
    query: async <T extends Row>(text: string, params: unknown[] = []) => (await q.query<T>(text, params)).rows,
  });
  const db: Db = {
    ...wrap(pg),
    transaction: (fn) => pg.transaction((tx) => fn(wrap(tx))),
    close: async () => {},
  };
  const reset = async () => {
    await pg.exec("TRUNCATE subscribers, follows, sends, email_volume, rate_limits, error_reports RESTART IDENTITY CASCADE");
  };
  return { db, reset, pg };
}

// Delivered emails are what a recipient would see. A repeated key returns the first answer and
// delivers nothing, as Resend does for 24 hours. `failures` scripts what the next calls do:
// "timeout_after_send" delivers and then times out (the dangerous case), "timeout" and "500"
// fail before anything is delivered.
export class FakeResend implements Mailer {
  delivered: { email: Email; key: string }[] = [];
  calls: string[] = [];
  failures: ("timeout_after_send" | "timeout" | "500")[] = [];
  private seen = new Map<string, string[]>();
  private n = 0;

  private async call(emails: Email[], key: string): Promise<string[]> {
    this.calls.push(key);
    const f = this.failures.shift();
    if (f === "timeout" || f === "500") throw new MailError(f === "500" ? "http" : "timeout", f === "500" ? 500 : null);
    let ids = this.seen.get(key);
    if (!ids) {
      ids = emails.map(() => `fake-${++this.n}`);
      this.seen.set(key, ids);
      for (const email of emails) this.delivered.push({ email, key });
    }
    if (f === "timeout_after_send") throw new MailError("timeout", null);
    return ids;
  }
  async send(email: Email, key: string) {
    return { id: (await this.call([email], key))[0] };
  }
  async batch(emails: Email[], key: string) {
    return { ids: await this.call(emails, key) };
  }
}

export class FakePostHog implements ServerAnalytics {
  events: { event: string; distinctId: string | null; properties: unknown }[] = [];
  async capture<E extends EventName>(event: E, distinctId: string | null, properties: EventMap[E]) {
    this.events.push({ event, distinctId, properties });
  }
}
