import type { MetadataRoute } from "next";
import { getCommittees, getIndex, getLegislators, getMeta } from "@/lib/data";

// Every page: home, the listing pages, committees, members, and every bill with the day it last
// had a recorded action.
const STATIC_PAGES = ["/committees", "/legislators", "/scorecard", "/methodology", "/download", "/about", "/privacy", "/status"];

export default async function sitemap(): Promise<MetadataRoute.Sitemap> {
  const [meta, index, committees, legislators] = await Promise.all([
    getMeta(),
    getIndex(),
    getCommittees(),
    getLegislators(),
  ]);
  const base = meta.site.url;
  const page = (p: string, priority: number) => ({
    url: new URL(p, base).toString(),
    lastModified: meta.generated_at_utc,
    changeFrequency: "daily" as const,
    priority,
  });
  return [
    { url: new URL("/", base).toString(), lastModified: meta.generated_at_utc, changeFrequency: "daily", priority: 1 },
    ...STATIC_PAGES.map((p) => page(p, 0.5)),
    ...committees.committees.map((c) => page(`/committees/${c.id}`, 0.4)),
    ...legislators.members.map((m) => page(`/legislators/${m.id}`, 0.4)),
    ...index.bills.map((b) => ({
      url: new URL(`/bill/${b.bill_number}`, base).toString(),
      lastModified: b.updated_at,
      changeFrequency: "daily" as const,
      priority: 0.6,
    })),
  ];
}
