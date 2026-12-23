// The shared-link image of the site itself.
import { getMeta } from "@/lib/data";
import { OG_SIZE, ogImage } from "@/lib/og";

export const size = OG_SIZE;
export const contentType = "image/png";
export const alt = "Which Virginia bills will become law?";

export default async function Image() {
  const meta = await getMeta();
  return ogImage({
    site: meta.site.name,
    kicker: `Virginia General Assembly · ${meta.session_year} session`,
    title: `Which ${meta.session_year} Virginia bills will become law?`,
    figure: null,
    caption: `${meta.counts.bills} House and Senate bills, each with a probability of becoming law`,
    footer: meta.preview ? "Preview" : "",
  });
}
