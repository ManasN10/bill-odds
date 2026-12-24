// The one place analytics events are named and sent (web rules; D-14, D-64). Every event and its
// properties are typed here; no property can hold an email address, form text or an IP address.
//
// Off unless the site was built with NEXT_PUBLIC_POSTHOG_KEY, and off for any visitor with Do
// Not Track or Global Privacy Control. Off, track() does nothing and posthog-js is never loaded.
// On, events go through this site's /ingest path (a Next.js rewrite), never straight to PostHog.
import { EXPERIMENT_KEY, INTERNAL_KEY, VISITOR_KEY, type Variant, trackingRefused } from "./experiment";

export type { Variant } from "./experiment";

type BillProps = { bill_number: string; variant: Variant | null };

export type EventMap = {
  bill_search_used: { query_type: "bill_number" | "keyword" | "patron"; results_count: number };
  bill_filter_used: { facet: "chamber" | "party" | "stage" | "forecast" | "sort" };
  bill_page_viewed: BillProps & { stage: number; tier: "likely" | "toss_up" | "long_shot" | null };
  bill_dwell_10s: BillProps;
  bill_dwell_30s: BillProps;
  why_card_viewed: BillProps & { placement: "card_below_forecast" | "collapsed_below" };
  follow_cta_clicked: BillProps;
  follow_form_submitted: BillProps;
  // Sent by the server when an address confirms, under the visitor's anonymous id (never the email).
  follow_confirmed: { variant: Variant | null; n_follows: number };
  derived_csv_downloaded: Record<string, never>;
  scorecard_viewed: Record<string, never>;
  methodology_viewed: Record<string, never>;
  web_vital_lcp: { value_ms: number; page: "bill" | "other"; variant: Variant | null };
};
export type EventName = keyof EventMap;

export const POSTHOG_KEY = process.env.NEXT_PUBLIC_POSTHOG_KEY ?? "";
export const EXPERIMENT_ON = process.env.NEXT_PUBLIC_EXPERIMENT_WHY_CARD === "on" && POSTHOG_KEY !== "";

type Client = { capture: (event: string, properties?: Record<string, unknown>) => void };
let client: Client | null = null;
let queue: [string, Record<string, unknown>][] = [];

export function enabled(): boolean {
  return POSTHOG_KEY !== "" && typeof window !== "undefined" && !trackingRefused(navigator, window as { doNotTrack?: string });
}

export function visitorId(): string | null {
  try {
    return enabled() ? window.localStorage.getItem(VISITOR_KEY) : null;
  } catch {
    return null;
  }
}

// The variant the <head> script assigned; null when the experiment is off or tracking refused.
export function currentVariant(): Variant | null {
  if (!EXPERIMENT_ON || typeof document === "undefined") return null;
  const v = document.documentElement.getAttribute("data-why-card");
  return v === "control" || v === "test" ? v : null;
}

export function track<E extends Exclude<EventName, "follow_confirmed">>(event: E, properties: EventMap[E]): void {
  if (!enabled()) return;
  if (client) client.capture(event, properties);
  else queue.push([event, properties]);
}

// The experiment's exposure, in the form PostHog's experiments read.
export function exposed(variant: Variant): void {
  if (!enabled()) return;
  const props = { $feature_flag: EXPERIMENT_KEY, $feature_flag_response: variant };
  if (client) client.capture("$feature_flag_called", props);
  else queue.push(["$feature_flag_called", props]);
}

// URLs keep their path only: a query string or fragment can carry a search, a confirmation or
// unsubscribe token, or anything else a reader typed. Every property whose name ends in "url",
// "referrer" or "pathname" is cut, not a fixed list: posthog-js also adds session properties
// to every event ($session_entry_url, $session_entry_referrer, ...), and a fixed list of four
// let a token from /unsubscribe?token=... reach PostHog that way (the launch audit, D-67).
const URL_PROP = /(url|referrer|pathname)$/i;
export function stripUrls(props: Record<string, unknown>): Record<string, unknown> {
  const out = { ...props };
  for (const [k, v] of Object.entries(out)) {
    if (URL_PROP.test(k) && typeof v === "string") out[k] = v.split(/[?#]/)[0];
  }
  delete out.$ip;
  return out;
}

// Called once by <Analytics /> after the page has loaded.
export async function start(): Promise<void> {
  if (!enabled() || client) return;
  const id = visitorId();
  const { default: posthog } = await import("posthog-js");
  posthog.init(POSTHOG_KEY, {
    api_host: "/ingest",
    ui_host: process.env.NEXT_PUBLIC_POSTHOG_REGION === "eu" ? "https://eu.posthog.com" : "https://us.posthog.com",
    person_profiles: "identified_only", // never identified: every visitor stays anonymous
    respect_dnt: true,
    persistence: "localStorage",
    bootstrap: id ? { distinctID: id, isIdentifiedID: false } : undefined,
    capture_pageview: "history_change",
    capture_pageleave: false,
    autocapture: false, // only the events above; no clicks, and never an input's value
    rageclick: false,
    capture_dead_clicks: false,
    capture_exceptions: false,
    capture_performance: false,
    enable_heatmaps: false,
    disable_session_recording: true,
    disable_surveys: true,
    disable_web_experiments: true,
    disable_product_tours: true,
    disable_conversations: true,
    disable_external_dependency_loading: true,
    advanced_disable_flags: true, // the variant is assigned locally (lib/experiment.ts)
    mask_all_text: true,
    mask_all_element_attributes: true,
    save_referrer: false,
    before_send: (event) => (event ? { ...event, properties: stripUrls(event.properties ?? {}) } : null),
  });
  const internal = (() => {
    try {
      return window.localStorage.getItem(INTERNAL_KEY) === "1";
    } catch {
      return false;
    }
  })();
  posthog.register({ internal, variant: currentVariant() });
  client = posthog;
  for (const [e, p] of queue) client.capture(e, p);
  queue = [];
}
