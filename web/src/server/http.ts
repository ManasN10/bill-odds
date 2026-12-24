// What the API routes share: the caller's IP (hashed before use), a size-capped JSON body, the
// same-origin check, the data tree on disk, and building the real dependencies from env.
import "server-only";
import type { Deps, Result } from "./alerts";
import { noAnalytics, posthogServer } from "./analytics";
import { type AlertsConfig, alertsConfig } from "./config";
import { readData } from "./data-files";
import { type Db, neonDb } from "./db";
import { resendMailer } from "./mailer";

const NO_STORE = { "Cache-Control": "no-store" };

export function clientIp(req: Request): string {
  // Vercel puts the caller first in x-forwarded-for; the value is only ever hashed.
  const first = req.headers.get("x-forwarded-for")?.split(",")[0]?.trim();
  return first || req.headers.get("x-real-ip") || "unknown";
}

// A JSON body of at most `max` characters, sent as application/json. Requiring the JSON type
// means a page on another site cannot post here without a CORS preflight, which is refused.
export async function readJson(req: Request, max = 10_000): Promise<unknown | undefined> {
  if (!req.headers.get("content-type")?.toLowerCase().startsWith("application/json")) return undefined;
  const text = await req.text();
  if (text.length > max) return undefined;
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}

// A browser always sends Origin on a POST; when it does, it must be this site.
export function sameOrigin(req: Request): boolean {
  const origin = req.headers.get("origin");
  if (!origin) return true;
  try {
    return new URL(origin).host === (req.headers.get("x-forwarded-host") ?? req.headers.get("host"));
  } catch {
    return false;
  }
}

export function json(r: Result): Response {
  return Response.json(r.body, { status: r.status, headers: NO_STORE });
}

export const notAvailable = (): Response => json({ status: 503, body: { ok: false, reason: "not_available" } });
export const badRequest = (): Response => json({ status: 400, body: { ok: false, reason: "invalid" } });
export const forbidden = (): Response => json({ status: 403, body: { ok: false, reason: "forbidden" } });

export function redirect(req: Request, to: string): Response {
  return new Response(null, { status: 303, headers: { Location: new URL(to, req.url).toString(), ...NO_STORE } });
}

// Runs fn with the production dependencies, or answers "not available" when alerts are off.
export async function withAlerts(
  fn: (d: Deps, c: AlertsConfig) => Promise<Response>,
  off: () => Response | Promise<Response> = notAvailable,
): Promise<Response> {
  const c = alertsConfig();
  if (!c) return off();
  const db: Db = await neonDb(c.databaseUrl);
  try {
    return await fn(
      {
        db,
        mailer: resendMailer(c.resendApiKey, c.emailFrom),
        analytics: c.posthogKey ? posthogServer(c.posthogKey, c.posthogHost) : noAnalytics,
        config: c,
        now: () => new Date(),
        readData,
      },
      c,
    );
  } finally {
    await db.close();
  }
}
