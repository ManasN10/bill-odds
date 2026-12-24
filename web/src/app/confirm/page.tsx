import type { Metadata } from "next";
import { alertsConfig } from "@/server/config";
import { plausibleToken } from "@/server/tokens";

export const metadata: Metadata = {
  title: "Confirm your alerts",
  robots: { index: false, follow: false },
  // The token is in this page's address; it must not travel to any other site.
  referrer: "no-referrer",
};

type Params = Promise<Record<string, string | string[] | undefined>>;

const RESULT: Record<string, { title: string; text: string }> = {
  confirmed: { title: "Alerts confirmed", text: "You will get an email on days when a bill you follow moves. Every email has an unsubscribe link." },
  expired: { title: "This link has expired", text: "Confirmation links work for 48 hours. Follow the bill again to get a new one." },
  invalid: { title: "This link does not work", text: "It may have been used already, or a newer link replaced it. Follow the bill again to get a new one." },
  unavailable: { title: "Email alerts are not available yet", text: "Nothing was confirmed or stored." },
};

// The confirmation email links here. Confirming takes a press of the button (a POST), so a mail
// scanner that opens the link confirms nothing (D-63).
export default async function ConfirmPage({ searchParams }: { searchParams: Params }) {
  const p = await searchParams;
  const state = typeof p.state === "string" && p.state in RESULT ? p.state : null;
  const on = alertsConfig() !== null;
  const shown = state ? RESULT[state] : !on ? RESULT.unavailable : plausibleToken(p.token) ? null : RESULT.invalid;
  return (
    <div className="max-w-xl space-y-4 text-slate-800">
      <h1 className="text-2xl font-semibold tracking-tight">{shown ? shown.title : "Confirm your alerts"}</h1>
      {shown ? (
        <p>{shown.text}</p>
      ) : (
        <form method="post" action="/api/confirm" className="space-y-3">
          <p>Press the button to start getting emails about the bills you chose.</p>
          <input type="hidden" name="token" value={p.token as string} />
          <button type="submit" className="rounded bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700">
            Confirm my alerts
          </button>
        </form>
      )}
    </div>
  );
}
