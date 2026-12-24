"use client";
// A bill page's analytics (D-14): the view, the experiment's exposure, 10- and 30-second dwell,
// and "Why the model thinks this" coming into view. Renders nothing; without analytics, does
// nothing.
import { useEffect } from "react";
import { EXPERIMENT_ON, currentVariant, enabled, exposed, track } from "@/lib/analytics";

type Props = { billNumber: string; stage: number; tier: "likely" | "toss_up" | "long_shot" | null };

export function BillTracking({ billNumber, stage, tier }: Props) {
  useEffect(() => {
    if (!enabled()) return;
    const variant = currentVariant();
    const base = { bill_number: billNumber, variant };
    track("bill_page_viewed", { ...base, stage, tier });
    if (EXPERIMENT_ON && variant) exposed(variant);
    const t10 = window.setTimeout(() => track("bill_dwell_10s", base), 10_000);
    const t30 = window.setTimeout(() => track("bill_dwell_30s", base), 30_000);
    // The explanation's body: laid out only when its placement is shown and, collapsed, open.
    let seen = false;
    const io = new IntersectionObserver((entries) => {
      for (const e of entries) {
        if (seen || !e.isIntersecting) continue;
        seen = true;
        const placement = (e.target as HTMLElement).dataset.whyBody as "card_below_forecast" | "collapsed_below";
        track("why_card_viewed", { ...base, placement });
        io.disconnect();
      }
    });
    document.querySelectorAll("[data-why-body]").forEach((el) => io.observe(el));
    return () => {
      window.clearTimeout(t10);
      window.clearTimeout(t30);
      io.disconnect();
    };
  }, [billNumber, stage, tier]);
  return null;
}
