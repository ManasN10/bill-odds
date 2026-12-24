import type { Metadata } from "next";
import { alertsConfig } from "@/server/config";
import { plausibleToken } from "@/server/tokens";

export const metadata: Metadata = {
  title: "Unsubscribe",
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

type Params = Promise<Record<string, string | string[] | undefined>>;

// Unsubscribe links in emails open this page. Opening it changes nothing (mail scanners open
// every link); the button does. Mail clients that support one-click unsubscribe post to
// /api/unsubscribe directly (RFC 8058).
export default async function UnsubscribePage({ searchParams }: { searchParams: Params }) {
  const p = await searchParams;
  const on = alertsConfig() !== null;
  let body: React.ReactNode;
  if (p.state === "done") {
    body = <p>You are unsubscribed. No more emails will be sent to this address, and the bills it followed were deleted.</p>;
  } else if (!on) {
    body = <p>Email alerts are not available yet, so there is nothing to unsubscribe from.</p>;
  } else if (!plausibleToken(p.token)) {
    body = <p>This unsubscribe link is incomplete. Use the link at the bottom of any email from Bill Odds.</p>;
  } else {
    body = (
      <form method="post" action="/api/unsubscribe" className="space-y-3">
        <p>Press the button to stop all emails from Bill Odds to this address.</p>
        <input type="hidden" name="token" value={p.token} />
        <input type="hidden" name="source" value="page" />
        <button type="submit" className="rounded bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700">
          Unsubscribe
        </button>
      </form>
    );
  }
  return (
    <div className="max-w-xl space-y-4 text-slate-800">
      <h1 className="text-2xl font-semibold tracking-tight">{p.state === "done" ? "Unsubscribed" : "Unsubscribe"}</h1>
      {body}
    </div>
  );
}
