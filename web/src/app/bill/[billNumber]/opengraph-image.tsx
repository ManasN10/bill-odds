// The shared-link image of a bill: its number, title, probability (or outcome) and stage.
import { getBill, getMeta } from "@/lib/data";
import { formatPercent, STATUS_LABEL, TIER_LABEL } from "@/lib/format";
import { OG_SIZE, ogImage } from "@/lib/og";

export const size = OG_SIZE;
export const contentType = "image/png";
export const alt = "A bill's chance of becoming law";

export default async function Image({ params }: { params: Promise<{ billNumber: string }> }) {
  const { billNumber } = await params;
  const [bill, meta] = await Promise.all([getBill(billNumber), getMeta()]);
  if (!bill) {
    return ogImage({ site: meta.site.name, kicker: "Virginia General Assembly", title: "Bill not found", figure: null, caption: "", footer: "" });
  }
  const open = bill.p_law !== null && bill.tier !== null;
  return ogImage({
    site: meta.site.name,
    kicker: `${bill.bill_number} · ${bill.chamber} bill · ${meta.session_year} session`,
    title: bill.title_short,
    figure: open ? formatPercent(bill.p_law!) : null,
    caption: open ? `chance of becoming law · ${TIER_LABEL[bill.tier!]}` : STATUS_LABEL[bill.status],
    footer: `Stage: ${bill.stage_label}${meta.preview ? " · Preview" : ""}`,
  });
}
