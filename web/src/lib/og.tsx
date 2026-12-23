// Open Graph images (next/og): what a link to the site shows when shared. 1200x630, the same
// neutral palette as the site, the probability as text with its tier word, never color alone.
import { ImageResponse } from "next/og";

export const OG_SIZE = { width: 1200, height: 630 };

export function ogImage({
  site,
  kicker,
  title,
  figure,
  caption,
  footer,
}: {
  site: string;
  kicker: string;
  title: string;
  figure: string | null;
  caption: string;
  footer: string;
}) {
  const clipped = title.length > 140 ? `${title.slice(0, 137)}…` : title;
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          padding: "56px 72px 48px",
          background: "#ffffff",
          color: "#0f172a",
          borderTop: "16px solid #0f172a",
        }}
      >
        <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
          <div style={{ fontSize: 30, color: "#475569" }}>{kicker}</div>
          <div style={{ fontSize: clipped.length > 80 ? 46 : 56, fontWeight: 700, lineHeight: 1.15 }}>{clipped}</div>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 28 }}>
          <div style={{ display: "flex", alignItems: "baseline", gap: 24 }}>
            {figure && <div style={{ fontSize: 120, fontWeight: 700, lineHeight: 1 }}>{figure}</div>}
            <div style={{ fontSize: 36, color: "#334155" }}>{caption}</div>
          </div>
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              borderTop: "2px solid #e2e8f0",
              paddingTop: 20,
              fontSize: 26,
              color: "#475569",
            }}
          >
            <div>{footer}</div>
            <div style={{ fontWeight: 700, color: "#0f172a" }}>{site}</div>
          </div>
        </div>
      </div>
    ),
    OG_SIZE,
  );
}
