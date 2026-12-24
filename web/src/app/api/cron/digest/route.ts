// POST /api/cron/digest: send the day's digest (D-15). Called once a day by digest.yml with
// `Authorization: Bearer $CRON_SECRET`. Refuses stale data (invariant 9) and is safe to rerun:
// one digest per address per day, retried under the same Resend Idempotency-Key.
import { sendDigest } from "@/server/alerts";
import { forbidden, json, withAlerts } from "@/server/http";
import { sameSecret } from "@/server/tokens";

export const maxDuration = 60;

export async function POST(req: Request): Promise<Response> {
  return withAlerts(async (d, c) => {
    const auth = req.headers.get("authorization") ?? "";
    if (!auth.startsWith("Bearer ") || !sameSecret(auth.slice(7), c.cronSecret)) return forbidden();
    return json(await sendDigest(d));
  });
}
