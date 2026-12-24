"use client";
// Starts analytics after the page has loaded (lib/analytics.ts), and reports the bill pages'
// largest contentful paint, a guardrail of the experiment (docs/EXPERIMENT_PLAN.md). Renders
// nothing, and without NEXT_PUBLIC_POSTHOG_KEY does nothing at all.
import { useReportWebVitals } from "next/web-vitals";
import { useEffect } from "react";
import { currentVariant, enabled, start, track } from "@/lib/analytics";

export function Analytics() {
  useEffect(() => {
    if (!enabled()) return;
    const go = () => void start();
    if (document.readyState === "complete") go();
    else window.addEventListener("load", go, { once: true });
  }, []);
  useReportWebVitals((m) => {
    if (m.name !== "LCP") return;
    const page = window.location.pathname.startsWith("/bill/") ? "bill" : "other";
    track("web_vital_lcp", { value_ms: Math.round(m.value), page, variant: currentVariant() });
  });
  return null;
}
