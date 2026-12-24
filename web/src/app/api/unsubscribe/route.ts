// One-click unsubscribe (RFC 8058). Every email's List-Unsubscribe header points here; a mail
// client POSTs "List-Unsubscribe=One-Click" and the address is unsubscribed at once, with a 200.
// The /unsubscribe page posts here too. A GET only shows that page: link scanners open every
// link in an email, so a GET must never unsubscribe anyone.
import { unsubscribe } from "@/server/alerts";
import { redirect, withAlerts } from "@/server/http";
import { plausibleToken } from "@/server/tokens";

export async function GET(req: Request): Promise<Response> {
  const token = new URL(req.url).searchParams.get("token");
  return redirect(req, plausibleToken(token) ? `/unsubscribe?token=${token}` : "/unsubscribe");
}

export async function POST(req: Request): Promise<Response> {
  // No origin check: mail providers post from their own servers. The token is the authority.
  const form = await req.formData().catch(() => null);
  const token = new URL(req.url).searchParams.get("token") ?? form?.get("token");
  const fromPage = form?.get("source") === "page";
  return withAlerts(async (d) => {
    await unsubscribe(d, token);
    return fromPage ? redirect(req, "/unsubscribe?state=done") : new Response("Unsubscribed.\n", { status: 200 });
  });
}
