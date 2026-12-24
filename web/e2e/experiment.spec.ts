// The why-card experiment in a real browser (D-14, D-64). Runs only against a build made with
// analytics and the experiment switched on:
//   NEXT_PUBLIC_POSTHOG_KEY=phc_e2e NEXT_PUBLIC_EXPERIMENT_WHY_CARD=on npm run build
//   NEXT_PUBLIC_POSTHOG_KEY=phc_e2e NEXT_PUBLIC_EXPERIMENT_WHY_CARD=on npx playwright test e2e/experiment.spec.ts
// Every request to /ingest is answered here, so nothing reaches PostHog.
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import path from "node:path";
import { expect, type Page, test } from "@playwright/test";

const ON = process.env.NEXT_PUBLIC_EXPERIMENT_WHY_CARD === "on" && Boolean(process.env.NEXT_PUBLIC_POSTHOG_KEY);
const DATA = path.join(__dirname, "..", "public", "data");
const index = JSON.parse(readFileSync(path.join(DATA, "bills", "index.json"), "utf8"));
const withDrivers = index.bills
  .map((b: { bill_number: string }) => JSON.parse(readFileSync(path.join(DATA, "bills", `${b.bill_number}.json`), "utf8")))
  .find((b: { drivers: unknown; status: string }) => b.drivers && b.status === "open");

test.skip(!ON, "needs a build with NEXT_PUBLIC_POSTHOG_KEY and NEXT_PUBLIC_EXPERIMENT_WHY_CARD=on");
// posthog-js drops events from user agents that look like bots, headless Chrome's included.
test.use({ userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36" });

// A request body as text, gzipped or not.
function bodyText(buf: Buffer | null): string {
  if (!buf) return "";
  try {
    return gunzipSync(buf).toString("utf8");
  } catch {
    return buf.toString("utf8");
  }
}

// FNV-1a as in lib/experiment.ts, to pick ids that land in each variant.
function variantOf(id: string) {
  const s = `exp-why-card-position-v1:${id}`;
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 0x01000193);
  return (h >>> 0) % 2 === 0 ? "control" : "test";
}
const idFor = (v: string) => Array.from({ length: 50 }, (_, i) => `00000000-0000-4000-8000-${String(i).padStart(12, "0")}`).find((id) => variantOf(id) === v)!;

async function capture(page: Page) {
  // posthog-js also reads navigator.webdriver and the brand list (which says HeadlessChrome) to
  // spot bots; the site's own config keeps that filter, so the test browser hides both.
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "userAgentData", { get: () => undefined });
    Object.defineProperty(navigator, "webdriver", { get: () => false });
  });
  const sent: { url: string; body: string }[] = [];
  const outside: string[] = [];
  await page.route("**/ingest/**", (r) => {
    sent.push({ url: r.request().url(), body: bodyText(r.request().postDataBuffer()) });
    return r.fulfill({ status: 200, contentType: "application/json", body: "{}" });
  });
  page.on("request", (r) => {
    if (/posthog\.com/.test(r.url())) outside.push(r.url());
  });
  return { sent, outside };
}

async function layoutShift(page: Page): Promise<number> {
  return page.evaluate(
    () =>
      new Promise<number>((resolve) => {
        let cls = 0;
        new PerformanceObserver((l) => {
          for (const e of l.getEntries() as (PerformanceEntry & { value: number; hadRecentInput: boolean })[]) if (!e.hadRecentInput) cls += e.value;
        }).observe({ type: "layout-shift", buffered: true });
        setTimeout(() => resolve(cls), 1500);
      }),
  );
}

for (const variant of ["control", "test"] as const) {
  test(`a ${variant} visitor sees one placement from the first paint, with no layout shift`, async ({ page }) => {
    test.skip(!withDrivers, "no open bill with an explanation in this data");
    await page.addInitScript((id) => window.localStorage.setItem("bo_vid", id), idFor(variant));
    const { sent, outside } = await capture(page);
    await page.goto(`/bill/${withDrivers.bill_number}`);
    await expect(page.locator("html")).toHaveAttribute("data-why-card", variant);
    await expect(page.locator(".why-test")).toBeVisible({ visible: variant === "test" });
    await expect(page.locator(".why-control")).toBeVisible({ visible: variant === "control" });
    expect(await layoutShift(page)).toBeLessThan(0.01);
    await expect.poll(() => sent.map((s) => s.body).join("\n")).toContain("$feature_flag_called");
    const all = sent.map((s) => decodeURIComponent(s.url) + s.body).join("\n");
    expect(all).toContain(`"$feature_flag_response":"${variant}"`);
    expect(all).not.toMatch(/\?q=|token=|@example/);
    expect(outside).toEqual([]);
  });
}

test("Do Not Track: no id, no variant, the open card, and nothing sent", async ({ browser }) => {
  const context = await browser.newContext({ extraHTTPHeaders: { DNT: "1" } });
  const page = await context.newPage();
  await page.addInitScript(() => Object.defineProperty(navigator, "doNotTrack", { get: () => "1" }));
  const { sent, outside } = await capture(page);
  await page.goto(`/bill/${withDrivers.bill_number}`);
  await page.waitForLoadState("load");
  await page.waitForTimeout(1000);
  expect(await page.evaluate(() => window.localStorage.getItem("bo_vid"))).toBeNull();
  await expect(page.locator("html")).not.toHaveAttribute("data-why-card", /.+/);
  await expect(page.locator(".why-test")).toBeVisible();
  expect(sent).toEqual([]);
  expect(outside).toEqual([]);
  await context.close();
});

test("a typed search is reported by kind only", async ({ page }) => {
  const { sent } = await capture(page);
  await page.goto("/");
  await page.getByLabel("Search by number, title or patron").fill("retirement");
  await expect.poll(() => sent.map((s) => s.body).join("\n"), { timeout: 8000 }).toContain("bill_search_used");
  const all = sent.map((s) => s.body).join("\n");
  expect(all).not.toContain("retirement");
  expect(all).toMatch(/"query_type":"(keyword|patron)"/);
});
