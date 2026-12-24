// Experiment exp-why-card-position-v1 (D-14, D-64): where "Why the model thinks this" sits.
//   control: collapsed, below the stage funnel.   test: an open card under the forecast.
// Until the experiment is switched on (NEXT_PUBLIC_EXPERIMENT_WHY_CARD=on with analytics on),
// everyone gets the open card.
//
// Assignment is local and deterministic: a hash of the visitor's random id splits visitors
// 50/50, so a visitor keeps one variant, the page never waits for a network flag, and the layout
// never shifts. A small script in <head> sets <html data-why-card="..."> before the first paint,
// and CSS shows the variant's placement. The analytics client reports the same variant.
export const EXPERIMENT_KEY = "exp-why-card-position-v1";
export const VISITOR_KEY = "bo_vid";
export const INTERNAL_KEY = "bo_internal";
export type Variant = "control" | "test";

// FNV-1a, 32 bits, of "<experiment>:<visitor id>"; even -> control, odd -> test. Self-contained,
// because headScript() inlines its source.
export function assignVariant(visitorId: string): "control" | "test" {
  const s = "exp-why-card-position-v1:" + visitorId;
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0) % 2 === 0 ? "control" : "test";
}

// Do Not Track or Global Privacy Control: no id, no analytics, no experiment.
export function trackingRefused(nav: { doNotTrack?: string | null; globalPrivacyControl?: boolean }, win?: { doNotTrack?: string | null }): boolean {
  return nav.doNotTrack === "1" || nav.doNotTrack === "yes" || win?.doNotTrack === "1" || nav.globalPrivacyControl === true;
}

// The <head> script: create the visitor id if needed, mark the owner's own devices (opening any
// page with #internal), and set the variant. Any failure (storage blocked) leaves the default.
export function headScript(experimentOn: boolean): string {
  return `(function(){try{var n=navigator,w=window;if(n.doNotTrack==="1"||n.doNotTrack==="yes"||w.doNotTrack==="1"||n.globalPrivacyControl===true)return;var s=w.localStorage;if(location.hash==="#internal")s.setItem(${JSON.stringify(INTERNAL_KEY)},"1");var v=s.getItem(${JSON.stringify(VISITOR_KEY)});if(!v){v=w.crypto.randomUUID();s.setItem(${JSON.stringify(VISITOR_KEY)},v)}${
    experimentOn ? `var a=${assignVariant.toString()};document.documentElement.setAttribute("data-why-card",a(v));` : ""
  }}catch(e){}})();`;
}
