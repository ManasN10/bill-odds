// Preview-only: links to every bill-page state, for review and the end-to-end tests. It exists
// only when the data is a preview (meta.json `preview`); with published data it is a 404, and
// the build prerenders nothing for it.
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { getMeta } from "@/lib/data";
import { STATE_TITLES, STATES } from "@/lib/fixtures";

export const metadata: Metadata = { title: "Bill page states (preview)", robots: { index: false } };

export default async function StatesIndex() {
  const meta = await getMeta();
  if (!meta.preview) notFound();
  return (
    <section className="space-y-3">
      <h1 className="text-2xl font-semibold tracking-tight">Bill page states</h1>
      <p className="max-w-prose text-slate-700">
        One real bill from the preview data, shown in every state a bill page can be in. Only the fields that define each
        state are changed. This page exists only in previews.
      </p>
      <ul className="list-disc space-y-1 pl-5">
        {STATES.map((s) => (
          <li key={s}>
            <Link className="underline" href={`/preview/states/${s}`}>
              {STATE_TITLES[s]}
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
