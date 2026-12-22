import type { Metadata } from "next";
import Link from "next/link";
import { StaleNotice } from "@/components/Freshness";
import { getMeta, getStatus } from "@/lib/data";
import "./globals.css";

export async function generateMetadata(): Promise<Metadata> {
  const meta = await getMeta();
  return {
    title: { default: meta.site.name, template: `%s · ${meta.site.name}` },
    description: `Calibrated probabilities that Virginia House and Senate bills of the ${meta.session_year} session become law.`,
  };
}

export default async function RootLayout({ children }: LayoutProps<"/">) {
  const [meta, status] = await Promise.all([getMeta(), getStatus()]);
  return (
    <html lang="en">
      <body className="flex min-h-screen flex-col">
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:bg-white focus:p-2"
        >
          Skip to content
        </a>
        <header className="border-b border-slate-200">
          <div className="mx-auto flex max-w-5xl items-baseline justify-between gap-4 px-4 py-4">
            <Link href="/" className="text-xl font-semibold tracking-tight">
              {meta.site.name}
            </Link>
            <p className="text-sm text-slate-600">
              Virginia General Assembly, {meta.session_year} session
            </p>
          </div>
        </header>
        <StaleNotice
          generatedAtUtc={status.generated_at_utc}
          staleAfterMinutes={status.stale_after_minutes}
        />
        <main id="main" className="mx-auto w-full max-w-5xl flex-1 px-4 py-6">
          {children}
        </main>
        <footer className="border-t border-slate-200 text-sm text-slate-600">
          <div className="mx-auto max-w-5xl space-y-1 px-4 py-4">
            <p>
              {meta.attribution} Source:{" "}
              <a className="underline" href={meta.source_url}>
                LIS data files
              </a>
              .
            </p>
            <p>
              Forecasts are statistical estimates, not predictions of any one vote. Model{" "}
              <span className="tabular-nums">{meta.model_version}</span>. Made by{" "}
              {meta.site.owner_name} ·{" "}
              <a className="underline" href={`mailto:${meta.site.contact_email}`}>
                {meta.site.contact_email}
              </a>
            </p>
          </div>
        </footer>
      </body>
    </html>
  );
}
