import type { MetadataRoute } from "next";
import { getIndex, getMeta } from "@/lib/data";

// The home page and every bill page, with the day each bill last had a recorded action. Pages
// added in later parts of Phase 4 join this list as they are built.
export default async function sitemap(): Promise<MetadataRoute.Sitemap> {
  const [meta, index] = await Promise.all([getMeta(), getIndex()]);
  const base = meta.site.url;
  return [
    { url: new URL("/", base).toString(), lastModified: meta.generated_at_utc, changeFrequency: "daily", priority: 1 },
    ...index.bills.map((b) => ({
      url: new URL(`/bill/${b.bill_number}`, base).toString(),
      lastModified: b.updated_at,
      changeFrequency: "daily" as const,
      priority: 0.6,
    })),
  ];
}
