import type { MetadataRoute } from "next";
import { getMeta } from "@/lib/data";

// Published data: everything may be crawled, and the sitemap lists every bill. A preview build
// (local data, meta.json `preview`) asks not to be indexed at all.
export default async function robots(): Promise<MetadataRoute.Robots> {
  const meta = await getMeta();
  if (meta.preview) return { rules: { userAgent: "*", disallow: "/" } };
  return {
    rules: { userAgent: "*", allow: "/", disallow: ["/preview/"] },
    sitemap: new URL("/sitemap.xml", meta.site.url).toString(),
  };
}
