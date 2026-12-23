"use client";
// Shown when a page fails to render (for example, a bill page rendered on its first visit whose
// data file cannot be read). Plain wording, a retry, and a way home; no technical detail.
import Link from "next/link";

export default function ErrorPage({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <section className="space-y-3 py-8">
      <h1 className="text-2xl font-semibold tracking-tight">This page could not be loaded</h1>
      <p className="max-w-prose text-slate-700">
        Something went wrong on our side. The forecasts themselves are unaffected. Try again, or go back to the list of
        bills.
      </p>
      <div className="flex gap-3">
        <button type="button" onClick={reset} className="rounded border border-slate-300 px-3 py-1.5 hover:bg-slate-50">
          Try again
        </button>
        <Link href="/" className="rounded border border-slate-300 px-3 py-1.5 hover:bg-slate-50">
          All bills
        </Link>
      </div>
    </section>
  );
}
