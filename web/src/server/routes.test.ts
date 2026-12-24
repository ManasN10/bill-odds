// The real route handlers, with only the outside world swapped: Neon -> PGlite, Resend -> the
// fake, the deployed data files -> fixtures. This checks the glue the logic tests cannot:
// headers, form posts, redirects, the origin check, the Bearer secret and RFC 8058's body.
import { readFileSync } from "node:fs";
import path from "node:path";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { Db } from "./db";
import { FakeResend, testDb } from "./testing/fakes";

const EX = path.resolve(__dirname, "../../../contracts/web/examples");
const ex = (f: string) => JSON.parse(readFileSync(path.join(EX, f), "utf8"));
const env = vi.hoisted(() => ({
  ALERTS_SENDING: "on",
  DATABASE_URL: "postgres://test",
  RESEND_API_KEY: "re_test",
  EMAIL_FROM: "Bill Odds <alerts@example.org>",
  SITE_URL: "https://bills.example.org",
  TOKEN_SECRET: "s".repeat(40),
  HASH_SALT: "h".repeat(20),
  CRON_SECRET: "c".repeat(40),
  ERROR_REPORTS: "on",
}));
const state = vi.hoisted(() => ({ db: null as unknown as Db, mail: null as unknown as FakeResend, files: {} as Record<string, unknown> }));

vi.mock("./db", () => ({ neonDb: async () => state.db }));
vi.mock("./mailer", async (orig) => ({ ...(await orig<typeof import("./mailer")>()), resendMailer: () => state.mail }));
vi.mock("./data-files", () => ({ readData: async (rel: string) => state.files[rel] ?? null }));

const subscribeRoute = await import("@/app/api/subscribe/route");
const confirmRoute = await import("@/app/api/confirm/route");
const unsubscribeRoute = await import("@/app/api/unsubscribe/route");
const digestRoute = await import("@/app/api/cron/digest/route");
const reportRoute = await import("@/app/api/report-error/route");

const SITE = "https://bills.example.org";
const jsonPost = (url: string, body: unknown, headers: Record<string, string> = {}) =>
  new Request(`${SITE}${url}`, {
    method: "POST",
    headers: { "content-type": "application/json", host: "bills.example.org", origin: SITE, "x-forwarded-for": "203.0.113.9", ...headers },
    body: JSON.stringify(body),
  });
const formPost = (url: string, fields: Record<string, string>, headers: Record<string, string> = {}) =>
  new Request(`${SITE}${url}`, { method: "POST", headers: { host: "bills.example.org", origin: SITE, ...headers }, body: new URLSearchParams(fields) });

let reset: () => Promise<void>;
beforeAll(async () => {
  ({ db: state.db, reset } = await testDb());
  for (const [k, v] of Object.entries(env)) vi.stubEnv(k, v);
});
afterAll(() => vi.unstubAllEnvs());
beforeEach(async () => {
  await reset();
  state.mail = new FakeResend();
  state.files = {
    "status.json": { ...ex("status.json"), generated_at_utc: new Date().toISOString().replace(/\.\d+Z$/, "Z"), data_through_date: "2027-01-12" },
    "digest/2027-01-12.json": ex("digest.json"),
  };
});

const link = (re: RegExp) => state.mail.delivered.at(-1)!.email.text.match(re)![1];

describe("the routes, end to end", () => {
  it("subscribe -> confirm by button -> digest -> one-click unsubscribe", async () => {
    const r = await subscribeRoute.POST(jsonPost("/api/subscribe", { email: "reader@example.org", follows: [{ kind: "bill", key: "HB1" }] }));
    expect([r.status, await r.json()]).toEqual([200, { ok: true }]);
    expect(r.headers.get("cache-control")).toBe("no-store");
    const token = link(/\/confirm\?token=([\w-]+)/);

    // The scanner's GET: a redirect to the page, and the address is still pending.
    const g = await confirmRoute.GET(new Request(`${SITE}/api/confirm?token=${token}`));
    expect([g.status, g.headers.get("location")]).toEqual([303, `${SITE}/confirm?token=${token}`]);
    expect((await state.db.query<{ status: string }>("SELECT status FROM subscribers"))[0].status).toBe("pending");
    const c = await confirmRoute.POST(formPost("/api/confirm", { token }));
    expect([c.status, c.headers.get("location")]).toEqual([303, `${SITE}/confirm?state=confirmed`]);

    expect((await digestRoute.POST(new Request(`${SITE}/api/cron/digest`, { method: "POST" }))).status).toBe(403);
    const wrong = new Request(`${SITE}/api/cron/digest`, { method: "POST", headers: { authorization: `Bearer ${"x".repeat(40)}` } });
    expect((await digestRoute.POST(wrong)).status).toBe(403);
    const ok = new Request(`${SITE}/api/cron/digest`, { method: "POST", headers: { authorization: `Bearer ${env.CRON_SECRET}` } });
    const dr = await digestRoute.POST(ok);
    expect(await dr.json()).toEqual({ ok: true, date: "2027-01-12", sent: 1, failed: 0, deferred: 0 });

    // RFC 8058: the mail client posts the fixed body to the List-Unsubscribe URL, with no origin.
    const header = state.mail.delivered.at(-1)!.email.headers["List-Unsubscribe"].slice(1, -1);
    const u = await unsubscribeRoute.POST(
      new Request(header, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" }, body: "List-Unsubscribe=One-Click" }),
    );
    expect([u.status, await u.text()]).toEqual([200, "Unsubscribed.\n"]);
    expect((await state.db.query<{ status: string }>("SELECT status FROM subscribers"))[0].status).toBe("unsubscribed");
  });

  it("the unsubscribe page's button posts the token and comes back to the page", async () => {
    await subscribeRoute.POST(jsonPost("/api/subscribe", { email: "reader@example.org", follows: [{ kind: "bill", key: "HB1" }] }));
    const token = link(/\/api\/unsubscribe\?token=([\w-]+)/);
    const g = await unsubscribeRoute.GET(new Request(`${SITE}/api/unsubscribe?token=${token}`));
    expect(g.headers.get("location")).toBe(`${SITE}/unsubscribe?token=${token}`);
    expect((await state.db.query<{ status: string }>("SELECT status FROM subscribers"))[0].status).toBe("pending");
    const u = await unsubscribeRoute.POST(formPost("/api/unsubscribe", { token, source: "page" }));
    expect([u.status, u.headers.get("location")]).toEqual([303, `${SITE}/unsubscribe?state=done`]);
    expect((await state.db.query<{ status: string }>("SELECT status FROM subscribers"))[0].status).toBe("unsubscribed");
  });

  it("refuses another site's form and a body that is not JSON", async () => {
    const cross = jsonPost("/api/subscribe", { email: "a@example.org", follows: [{ kind: "bill", key: "HB1" }] }, { origin: "https://evil.example" });
    expect((await subscribeRoute.POST(cross)).status).toBe(403);
    const plain = new Request(`${SITE}/api/subscribe`, { method: "POST", headers: { "content-type": "text/plain", host: "bills.example.org" }, body: "{}" });
    expect((await subscribeRoute.POST(plain)).status).toBe(400);
    const big = jsonPost("/api/subscribe", { email: "a@example.org", follows: [], pad: "x".repeat(20_000) });
    expect((await subscribeRoute.POST(big)).status).toBe(400);
    expect((await confirmRoute.POST(formPost("/api/confirm", { token: "t".repeat(43) }, { origin: "https://evil.example" }))).status).toBe(403);
    expect(state.mail.calls).toHaveLength(0);
  });

  it("stores a data-issue report", async () => {
    const r = await reportRoute.POST(jsonPost("/api/report-error", { bill_number: "HB1", category: "other", message: "Wrong date shown.", page_url: "/bill/HB1" }));
    expect(r.status).toBe(200);
    expect(await state.db.query("SELECT bill_number FROM error_reports")).toEqual([{ bill_number: "HB1" }]);
  });

  it("answers not available, storing nothing, once a key is missing", async () => {
    vi.stubEnv("RESEND_API_KEY", "");
    const r = await subscribeRoute.POST(jsonPost("/api/subscribe", { email: "a@example.org", follows: [{ kind: "bill", key: "HB1" }] }));
    expect([r.status, await r.json()]).toEqual([503, { ok: false, reason: "not_available" }]);
    expect(await state.db.query("SELECT * FROM subscribers")).toHaveLength(0);
    vi.stubEnv("RESEND_API_KEY", env.RESEND_API_KEY);
  });
});
