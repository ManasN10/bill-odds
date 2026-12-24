"use client";
// Small pieces that report one analytics event each (lib/analytics.ts). Without analytics they
// render their children and do nothing else.
import { useEffect } from "react";
import { track } from "@/lib/analytics";

export function TrackView({ event }: { event: "scorecard_viewed" | "methodology_viewed" }) {
  useEffect(() => track(event, {}), [event]);
  return null;
}

export function TrackedDownload(props: React.AnchorHTMLAttributes<HTMLAnchorElement>) {
  return <a {...props} onClick={() => track("derived_csv_downloaded", {})} />;
}
