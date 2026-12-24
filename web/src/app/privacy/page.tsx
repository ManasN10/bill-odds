import type { Metadata } from "next";
import { getMeta } from "@/lib/data";

export const metadata: Metadata = {
  title: "Privacy",
  description: "What Bill Odds collects about readers, and what email alerts store when they are on.",
  alternates: { canonical: "/privacy" },
};

// Which features this build has switched on (fixed when the site is built). The page describes
// the site as built, and the stores listed below are exactly the columns of
// web/db/migrations/001_alerts.sql (D-15, invariant 8).
const ALERTS_ON = process.env.NEXT_PUBLIC_ALERTS === "on";
const REPORTS_ON = process.env.NEXT_PUBLIC_ERROR_REPORTS === "on";
const ANALYTICS_ON = Boolean(process.env.NEXT_PUBLIC_POSTHOG_KEY);
const EXPERIMENT_ON = ANALYTICS_ON && process.env.NEXT_PUBLIC_EXPERIMENT_WHY_CARD === "on";

export default async function PrivacyPage() {
  const meta = await getMeta();
  const contact = meta.site.contact_email;
  return (
    <div className="max-w-3xl space-y-6 text-slate-800">
      <h1 className="text-2xl font-semibold tracking-tight">Privacy</h1>
      <section aria-labelledby="now-heading" className="space-y-2">
        <h2 id="now-heading" className="text-lg font-semibold">
          Today
        </h2>
        <ul className="list-disc space-y-1 pl-5">
          <li>
            {ANALYTICS_ON
              ? "No accounts, no cookies and no advertising. Anonymous usage statistics are on, as described below."
              : "No accounts, no cookies, no advertising and no analytics."}
          </li>
          <li>Fonts and charts are served from this site, so reading a page sends nothing to a third party.</li>
          {ALERTS_ON ? (
            <li>Email alerts are on. What they store is listed below.</li>
          ) : (
            <li>
              Email alerts are not available yet. The Follow button says so and sends nothing: no email address leaves your browser
              and nothing is stored.
            </li>
          )}
          {REPORTS_ON ? (
            <li>&ldquo;Report a data issue&rdquo; stores your report as listed below.</li>
          ) : (
            <li>&ldquo;Report a data issue&rdquo; opens an email to {contact} in your own mail program; the site stores nothing.</li>
          )}
          <li>The hosting provider handles requests to deliver pages, as any web host does.</li>
        </ul>
      </section>
      <section aria-labelledby="alerts-heading" className="space-y-2">
        <h2 id="alerts-heading" className="text-lg font-semibold">
          {ALERTS_ON ? "What email alerts store" : "What email alerts will store when they are on"}
        </h2>
        <ul className="list-disc space-y-1 pl-5">
          <li>
            Your email address, the bills you follow, whether the address is waiting for confirmation, confirmed or unsubscribed, and
            when each of those happened.
          </li>
          <li>
            For each daily email: its date, the bill updates it listed, whether it was sent, and the message id from the email
            service.
          </li>
          <li>
            Confirmation and unsubscribe links are stored only as one-way fingerprints (hashes), so a copy of the database could not
            be used to confirm or unsubscribe anyone.
          </li>
          <li>
            To stop abuse, sign-ups are counted per connection and per address under one-way fingerprints of the IP address and the
            email address, never the address or IP itself. The counts are deleted after two days.
          </li>
          <li>
            If usage statistics are on when you sign up: the random visitor id they use and which version of the bill page you saw,
            so confirmations can be counted by version. The visitor id is deleted as soon as you confirm (or unsubscribe); the
            version is kept, so unsubscribes can be counted by version too. Never your email address.
          </li>
          <li>
            Nothing is sent until you press the button in the confirmation email. A sign-up that is never confirmed is deleted a
            week after its link expires. Every email has a one-click unsubscribe link.
            Unsubscribing deletes the bills you followed and keeps the address only marked unsubscribed, so nothing more is sent to
            it. To have it deleted entirely, write to {contact}.
          </li>
          <li>
            The database is hosted by Neon and the emails are sent by Resend, which receive what they need to do that. Nothing is
            sold or shared for advertising.
          </li>
        </ul>
      </section>
      <section aria-labelledby="reports-heading" className="space-y-2">
        <h2 id="reports-heading" className="text-lg font-semibold">
          {REPORTS_ON ? "What a data-issue report stores" : "What data-issue reports will store when the form is on"}
        </h2>
        <p>The bill, the kind of problem, your message, the page it was sent from and the time. No email address and no IP address.</p>
      </section>
      <section aria-labelledby="stats-heading" className="space-y-2">
        <h2 id="stats-heading" className="text-lg font-semibold">
          {ANALYTICS_ON ? "Usage statistics" : "If usage statistics are added"}
        </h2>
        {ANALYTICS_ON ? (
          <ul className="list-disc space-y-1 pl-5">
            <li>
              Your browser keeps a random visitor id in its local storage. It is not a cookie and says nothing about you; clearing
              site data removes it.
            </li>
            <li>
              Under that id we count page views and a few actions: searches (only their kind and number of results, never the
              words), filters, bill page views, time on a bill page, opening the follow form, the CSV download, and page speed.
            </li>
            <li>
              Never your email address, anything you type into a form, or your IP address. Addresses in the page links are cut to
              their path, and the statistics service is set to discard IP addresses. Statistics go through this site, not straight
              to the service (PostHog).
            </li>
            {EXPERIMENT_ON && (
              <li>
                We are testing where the &ldquo;Why the model thinks this&rdquo; section sits on bill pages: half of visitors see it
                open under the forecast, half see it collapsed lower down. Both see the same explanation.
              </li>
            )}
            <li>With Do Not Track or Global Privacy Control set in your browser, nothing is stored or sent.</li>
          </ul>
        ) : (
          <p>
            They would count page views and clicks without your email address, anything you type into a form, or your IP address.
            This page will say so before they start.
          </p>
        )}
      </section>
      <p>
        Questions:{" "}
        <a href={`mailto:${contact}`} className="underline underline-offset-2">
          {contact}
        </a>
        .
      </p>
    </div>
  );
}
