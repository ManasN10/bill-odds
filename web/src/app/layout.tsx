import type { Metadata, Viewport } from "next";
import localFont from "next/font/local";
import Link from "next/link";
import { Analytics } from "@/components/Analytics";
import { StaleNotice } from "@/components/Freshness";
import { DataNotice } from "@/components/DataNotice";
import { PreviewBanner } from "@/components/PreviewBanner";
import { EXPERIMENT_ON, POSTHOG_KEY } from "@/lib/analytics";
import { getMeta, getStatus } from "@/lib/data";
import { headScript } from "@/lib/experiment";
import "./globals.css";

// Variable fonts from the @fontsource-variable packages (OFL), copied into the build: no font
// request ever goes to a third party, and the build needs no network.
// No italic file: the site sets no italic text, and each preloaded file delays the first
// paint on a slow phone (Lighthouse, part 5).
const inter = localFont({
  src: "../../node_modules/@fontsource-variable/inter/files/inter-latin-wght-normal.woff2",
  variable: "--font-inter",
  display: "swap",
});
// Not preloaded: numbers show in the fallback's tabular figures until it arrives, so it does
// not compete with the text font for the first paint.
const mono = localFont({
  src: "../../node_modules/@fontsource-variable/jetbrains-mono/files/jetbrains-mono-latin-wght-normal.woff2",
  variable: "--font-mono-numbers",
  display: "swap",
  preload: false,
});

export const viewport: Viewport = { width: "device-width", initialScale: 1 };

export async function generateMetadata(): Promise<Metadata> {
  const meta = await getMeta();
  const description = `Probabilities that Virginia House and Senate bills of the ${meta.session_year} session become law.`;
  return {
    metadataBase: new URL(meta.site.url),
    title: { default: meta.site.name, template: `%s · ${meta.site.name}` },
    description,
    openGraph: { siteName: meta.site.name, type: "website", locale: "en_US" },
    twitter: { card: "summary_large_image" },
    // A preview is never indexed (robots.ts says the same to crawlers).
    robots: meta.preview ? { index: false, follow: false } : undefined,
  };
}

// Topic pages are left out until topic tags exist: LIS publishes no subject tags for 2025-2027
// (D-59), so there is no link to them either.
const NAV = [
  ["/", "Bills"],
  ["/committees", "Committees"],
  ["/legislators", "Legislators"],
  ["/scorecard", "Scorecard"],
  ["/methodology", "Methodology"],
] as const;

export default async function RootLayout({ children }: LayoutProps<"/">) {
  const [meta, status] = await Promise.all([getMeta(), getStatus()]);
  return (
    <html lang="en" className={`${inter.variable} ${mono.variable}`} suppressHydrationWarning={EXPERIMENT_ON}>
      {POSTHOG_KEY && (
        <head>
          {/* Runs before the first paint (lib/experiment.ts); only with analytics built in. */}
          <script dangerouslySetInnerHTML={{ __html: headScript(EXPERIMENT_ON) }} />
        </head>
      )}
      <body className="flex min-h-screen flex-col">
        <Analytics />
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:bg-white focus:p-2"
        >
          Skip to content
        </a>
        <header className="border-b border-slate-200">
          <div className="mx-auto flex max-w-5xl items-baseline justify-between gap-4 px-4 py-4">
            <Link href="/" className="whitespace-nowrap text-xl font-semibold tracking-tight">
              {meta.site.name}
            </Link>
            <p className="text-right text-sm text-slate-600">
              Virginia General Assembly, {meta.session_year} session
            </p>
          </div>
          <nav aria-label="Site" className="mx-auto max-w-5xl px-4 pb-3">
            <ul className="flex flex-wrap gap-x-5 gap-y-1 text-sm">
              {NAV.map(([href, label]) => (
                <li key={href}>
                  <Link href={href} className="text-slate-700 underline-offset-4 hover:text-slate-950 hover:underline">
                    {label}
                  </Link>
                </li>
              ))}
            </ul>
          </nav>
        </header>
        {meta.preview && <PreviewBanner note={meta.preview.note} />}
        {meta.data_notice && <DataNotice text={meta.data_notice} />}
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
              <span className="pct">{meta.model_version}</span>. Made by{" "}
              {meta.site.owner_name} ·{" "}
              <a className="underline" href={`mailto:${meta.site.contact_email}`}>
                {meta.site.contact_email}
              </a>
            </p>
            <p className="flex flex-wrap gap-x-4">
              <Link className="underline" href="/about">
                About
              </Link>
              <Link className="underline" href="/download">
                Download
              </Link>
              <Link className="underline" href="/privacy">
                Privacy
              </Link>
              <Link className="underline" href="/status">
                Status
              </Link>
            </p>
          </div>
        </footer>
      </body>
    </html>
  );
}
