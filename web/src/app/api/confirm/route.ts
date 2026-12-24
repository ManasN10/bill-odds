// Confirmation. The email links to the /confirm page, which has a button that POSTs here. A GET
// never confirms anything: mail scanners open links on their own, and an address someone else
// entered must not be confirmed by its mailbox's scanner.
import { confirm } from "@/server/alerts";
import { forbidden, redirect, sameOrigin, withAlerts } from "@/server/http";
import { plausibleToken } from "@/server/tokens";

export async function GET(req: Request): Promise<Response> {
  const token = new URL(req.url).searchParams.get("token");
  return redirect(req, plausibleToken(token) ? `/confirm?token=${token}` : "/confirm?state=invalid");
}

export async function POST(req: Request): Promise<Response> {
  if (!sameOrigin(req)) return forbidden();
  const form = await req.formData().catch(() => null);
  const token = form?.get("token");
  return withAlerts(
    async (d) => redirect(req, `/confirm?state=${await confirm(d, token)}`),
    async () => redirect(req, "/confirm?state=unavailable"),
  );
}
