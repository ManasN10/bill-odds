import type { NextConfig } from "next";

// Classic static generation (D-51): the home page and the top bill pages are built from the JSON
// in public/data/ when the pipeline runs `next build`; other bill pages render on first visit
// (dynamicParams + revalidate in app/bill/[billNumber]/page.tsx). Cache Components is left off:
// it makes data reads dynamic by default and does not support dynamicParams.
// Analytics (D-14, lib/analytics.ts) reach PostHog only through this site's /ingest path, and
// the path exists only in a build with a PostHog key: without one there is nothing to proxy.
const POSTHOG = process.env.NEXT_PUBLIC_POSTHOG_KEY ? (process.env.NEXT_PUBLIC_POSTHOG_REGION === "eu" ? "eu" : "us") : null;

const nextConfig: NextConfig = {
  poweredByHeader: false,
  skipTrailingSlashRedirect: POSTHOG !== null, // PostHog's API paths end in a slash
  async rewrites() {
    if (!POSTHOG) return [];
    return [
      { source: "/ingest/static/:path*", destination: `https://${POSTHOG}-assets.i.posthog.com/static/:path*` },
      { source: "/ingest/:path*", destination: `https://${POSTHOG}.i.posthog.com/:path*` },
    ];
  },
  // Bill pages not prerendered at build are rendered on their first visit (D-51); the server
  // function then reads the bill's JSON from disk, so the data must ship with it.
  outputFileTracingIncludes: {
    "/bill/*": ["./public/data/**/*.json"],
    // The digest route reads the day's status and digest files from disk (D-15).
    "/api/cron/digest": ["./public/data/status.json", "./public/data/digest/*.json"],
  },
  // Without these two settings, `next dev` writes extra instruction files into this folder.
  agentRules: false,
  experimental: { agentUpgrade: false },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
