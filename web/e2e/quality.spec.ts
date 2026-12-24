// The Phase 4 quality gate: accessibility (axe, WCAG 2.2 AA), every route in the sitemap renders,
// every internal link resolves, and a screenshot of every page type at 390 and 1280 px.
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";

const DATA = path.join(__dirname, "../public/data");
const read = (f: string) => JSON.parse(readFileSync(path.join(DATA, f), "utf8"));
const index = read("bills/index.json") as { bills: { bill_number: string; p_law: number | null }[] };
const committees = read("committees.json") as { committees: { id: string }[] };
const legislators = read("legislators.json") as { members: { id: string }[] };
const openBill = index.bills.filter((b) => b.p_law !== null).sort((a, b) => b.p_law! - a.p_law!)[0];
const decidedBill = index.bills.find((b) => b.p_law === null)!;

// One page of every type. Phase 4 requires axe on home, bill and scorecard; the rest are
// checked too because they share the layout and tables.
const PAGES: [string, string][] = [
  ["home", "/"],
  ["bill-open", `/bill/${openBill.bill_number}`],
  ["bill-decided", `/bill/${decidedBill.bill_number}`],
  ["scorecard", "/scorecard"],
  ["committees", "/committees"],
  ["committee", `/committees/${committees.committees[0].id}`],
  ["legislators", "/legislators"],
  ["legislator", `/legislators/${legislators.members[0].id}`],
  ["methodology", "/methodology"],
  ["download", "/download"],
  ["about", "/about"],
  ["privacy", "/privacy"],
  ["status", "/status"],
  ["confirm", "/confirm"],
  ["unsubscribe", "/unsubscribe"],
  ["not-found", "/bill/HB99999"],
];

// Charts load after the text (dynamic import), so wait for the network to settle before
// auditing, or axe would check a page without its SVG.
async function settle(page: Page) {
  await page.waitForLoadState("networkidle");
}

for (const [name, url] of PAGES) {
  test(`axe: ${name} has no WCAG 2.2 AA violations`, async ({ page }) => {
    await page.goto(url);
    await settle(page);
    const result = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    const summary = result.violations.map((v) => `${v.id} (${v.impact}): ${v.nodes.length} × ${v.nodes[0]?.target.join(" ")}`);
    expect(summary).toEqual([]);
  });

  test(`route: ${name} at both sizes`, async ({ page }, info) => {
    const response = await page.goto(url);
    expect(response?.status()).toBe(name === "not-found" ? 404 : 200);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await settle(page);
    // Nothing wider than the viewport: a horizontal scrollbar on a phone is a layout bug.
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow).toBeLessThanOrEqual(0);
    await page.screenshot({ path: `screenshots/route-${name}-${info.project.name}.png`, fullPage: true });
  });
}

test("keyboard: the first Tab shows a visible focus ring", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("Tab");
  const outline = await page.evaluate(() => {
    const el = document.activeElement as HTMLElement;
    const s = getComputedStyle(el);
    return { tag: el.tagName, outline: s.outlineStyle, width: s.outlineWidth, shadow: s.boxShadow };
  });
  expect(outline.tag).toBe("A");
  expect(outline.outline !== "none" || outline.shadow !== "none").toBe(true);
});

// Every URL in the sitemap answers 200 with a heading, and every internal link on those pages
// resolves. Run once (desktop): links are the same at both sizes.
test("links: every sitemap route renders and no internal link is broken", async ({ page, request }, info) => {
  test.skip(info.project.name !== "desktop", "links do not depend on the viewport");
  test.setTimeout(300_000);
  const xml = await (await request.get("/sitemap.xml")).text();
  const routes = [...xml.matchAll(/<loc>([^<]+)<\/loc>/g)].map((m) => new URL(m[1]).pathname);
  expect(routes.length).toBeGreaterThan(100);

  const linked = new Set<string>();
  const external = new Set<string>();
  for (const route of routes) {
    const response = await page.goto(route);
    expect(response?.status(), route).toBe(200);
    for (const href of await page.locator("a[href]").evaluateAll((as) => as.map((a) => (a as HTMLAnchorElement).href))) {
      const u = new URL(href);
      if (u.origin === new URL(page.url()).origin) linked.add(u.pathname);
      else if (u.protocol.startsWith("http")) external.add(u.origin + u.pathname);
    }
  }
  const broken: string[] = [];
  for (const p of linked) {
    const r = await request.get(p);
    if (r.status() !== 200) broken.push(`${p} -> ${r.status()}`);
  }
  expect(broken).toEqual([]);
  // The external links are checked by hand (they need the network); attach the list as evidence.
  mkdirSync(info.outputDir, { recursive: true });
  writeFileSync(path.join(info.outputDir, "external-links.txt"), [...external].sort().join("\n"));
  console.log(`checked ${routes.length} sitemap routes, ${linked.size} internal links; ${external.size} external URLs`);
});
