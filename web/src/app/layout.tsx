import type { Metadata, Viewport } from "next";
import localFont from "next/font/local";
import Link from "next/link";
import { StaleNotice } from "@/components/Freshness";
import { PreviewBanner } from "@/components/PreviewBanner";
import { getMeta, getStatus } from "@/lib/data";
import "./globals.css";

// Variable fonts from the @fontsource-variable packages (OFL), copied into the build: no font
// request ever goes to a third party, and the build needs no network.
const inter = localFont({
  src: [
    { path: "../../node_modules/@fontsource-variable/inter/files/inter-latin-wght-normal.woff2", style: "normal" },
    { path: "../../node_modules/@fontsource-variable/inter/files/inter-latin-wght-italic.woff2", style: "italic" },
  ],
  variable: "--font-inter",
  display: "swap",
});
const mono = localFont({
  src: "../../node_modules/@fontsource-variable/jetbrains-mono/files/jetbrains-mono-latin-wght-normal.woff2",
  variable: "--font-mono-numbers",
  display: "swap",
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

export default async function RootLayout({ children }: LayoutProps<"/">) {
  const [meta, status] = await Promise.all([getMeta(), getStatus()]);
  return (
    <html lang="en" className={`${inter.variable} ${mono.variable}`}>
      <body className="flex min-h-screen flex-col">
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
        </header>
        {meta.preview && <PreviewBanner note={meta.preview.note} />}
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
          </div>
        </footer>
      </body>
    </html>
  );
}
