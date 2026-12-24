// POST /api/report-error: "Report a data issue" (D-15). Stores the report for the owner to read;
// sends nothing. Off until ERROR_REPORTS=on with a database (server/config.ts).
import { reportError } from "@/server/alerts";
import { reportsConfig } from "@/server/config";
import { neonDb } from "@/server/db";
import { badRequest, clientIp, forbidden, json, notAvailable, readJson, sameOrigin } from "@/server/http";

export async function POST(req: Request): Promise<Response> {
  if (!sameOrigin(req)) return forbidden();
  const c = reportsConfig();
  if (!c) return notAvailable();
  const body = await readJson(req);
  if (body === undefined) return badRequest();
  const db = await neonDb(c.databaseUrl);
  try {
    return json(await reportError({ db, now: () => new Date(), config: c }, body, clientIp(req)));
  } finally {
    await db.close();
  }
}
