import type { Metadata } from "next";
import { getMeta } from "@/lib/data";

export const metadata: Metadata = {
  title: "Privacy",
  description: "What Bill Odds collects about readers: today, nothing.",
  alternates: { canonical: "/privacy" },
};

// Describes the site as it is. When email alerts (Phase 5) or analytics are switched on, this
// page changes in the same release, within the limits it states.
export default async function PrivacyPage() {
  const meta = await getMeta();
  return (
    <div className="max-w-3xl space-y-6 text-slate-800">
      <h1 className="text-2xl font-semibold tracking-tight">Privacy</h1>
      <section aria-labelledby="now-heading" className="space-y-2">
        <h2 id="now-heading" className="text-lg font-semibold">
          Today
        </h2>
        <ul className="list-disc space-y-1 pl-5">
          <li>No accounts, no cookies, no advertising and no analytics.</li>
          <li>Fonts and charts are served from this site, so reading a page sends nothing to a third party.</li>
          <li>
            Email alerts are not available yet. The Follow button says so and sends nothing: no email address leaves your browser and
            nothing is stored.
          </li>
          <li>
            &ldquo;Report a data issue&rdquo; opens an email to {meta.site.contact_email} in your own mail program; the site stores
            nothing.
          </li>
          <li>The hosting provider handles requests to deliver pages, as any web host does.</li>
        </ul>
      </section>
      <section aria-labelledby="later-heading" className="space-y-2">
        <h2 id="later-heading" className="text-lg font-semibold">
          If email alerts and usage statistics are added
        </h2>
        <ul className="list-disc space-y-1 pl-5">
          <li>
            Alerts would store your email address and the bills or topics you follow, and nothing else. Every email would carry a
            one-click unsubscribe.
          </li>
          <li>
            Usage statistics would count page views and clicks without your email address, anything you type into a form, or your IP
            address.
          </li>
          <li>Nothing would be sold or shared for advertising. This page will say so before either starts.</li>
        </ul>
      </section>
      <p>
        Questions:{" "}
        <a href={`mailto:${meta.site.contact_email}`} className="underline underline-offset-2">
          {meta.site.contact_email}
        </a>
        .
      </p>
    </div>
  );
}
