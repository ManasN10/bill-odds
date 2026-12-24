// POST /api/subscribe: follow bills by email (D-15). Off, and storing nothing, until alerts are
// configured (server/config.ts).
import { subscribe } from "@/server/alerts";
import { badRequest, clientIp, forbidden, json, readJson, sameOrigin, withAlerts } from "@/server/http";

export async function POST(req: Request): Promise<Response> {
  if (!sameOrigin(req)) return forbidden();
  return withAlerts(async (d) => {
    const body = await readJson(req);
    if (body === undefined) return badRequest();
    return json(await subscribe(d, body, clientIp(req)));
  });
}
