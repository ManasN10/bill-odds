// Smoke tests of the built site with the data in web/public/data/ (published, or a preview).
// Screenshots go to screenshots/<page>-<phone|desktop>.png for review at 390 and 1280 px.
import { expect, test } from "@playwright/test";
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import path from "node:path";

const DATA = path.join(__dirname, "../public/data");
const read = (f: string) => JSON.parse(readFileSync(path.join(DATA, f), "utf8"));
type Row = { bill_number: string; title_short: string; p_law: number | null; status: string; patron_party: string | null };
const index = read("bills/index.json") as { bills: Row[] };
const status = read("status.json") as { generated_at_utc: string; stale_after_minutes: number };
const meta = read("meta.json") as { preview: { note: string } | null };
const openBill = index.bills.filter((b) => b.p_law !== null).sort((a, b) => b.p_law! - a.p_law!)[0];
const decidedBill = index.bills.find((b) => b.p_law === null && b.status !== "awaiting_record");
const withDrivers = readdirSync(path.join(DATA, "bills"))
  .filter((f) => f !== "index.json")
  .map((f) => read(`bills/${f}`))
  .find((b) => b.drivers && b.drivers.up.length > 0);

test("home shows the session, the three lists and every bill", async ({ page }, info) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByText(`${index.bills.length} bills`, { exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "Session calendar" })).toContainText("Crossover");
  for (const heading of ["Biggest moves in 24 hours", /On a docket today/, "New this week"]) {
    await expect(page.getByRole("heading", { name: heading })).toBeVisible();
  }
  // Search sits right under the session bar, above the three lists.
  const searchTop = (await page.getByRole("search", { name: "Find bills" }).boundingBox())!.y;
  const listsTop = (await page.getByRole("heading", { name: "New this week" }).boundingBox())!.y;
  const barBottom = await page.getByRole("region", { name: "Session calendar" }).evaluate((e) => e.getBoundingClientRect().bottom);
  expect(searchTop).toBeGreaterThan(barBottom);
  expect(searchTop).toBeLessThan(listsTop);
  // New this week: five bills, the rest behind "Show all".
  const newList = page.getByRole("region", { name: "New this week" });
  const home = read("home.json") as { new_bills: unknown[] };
  await expect(newList.locator(":scope > ul > li")).toHaveCount(Math.min(5, home.new_bills.length));
  if (home.new_bills.length > 5) {
    await newList.getByText(`Show all ${home.new_bills.length}`).click();
    await expect(newList.locator("li")).toHaveCount(home.new_bills.length);
    await newList.getByText("Show fewer").click();
  }
  // No accuracy claim before the scorecard exists (invariant 4).
  await expect(page.locator('meta[name="description"]')).toHaveAttribute(
    "content",
    /^Probabilities that Virginia House and Senate bills/,
  );
  await page.screenshot({ path: `screenshots/home-${info.project.name}.png` });
  await page.screenshot({ path: `screenshots/home-full-${info.project.name}.png`, fullPage: true });
});

test("a preview says so on every page", async ({ page }) => {
  test.skip(!meta.preview, "published data, not a preview");
  for (const url of ["/", `/bill/${openBill.bill_number}`]) {
    await page.goto(url);
    await expect(page.getByRole("note", { name: "Preview" })).toContainText("not live yet");
  }
});

test("search finds bills by loose number, keyword and filter", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText(`${index.bills.length} bills`, { exact: true })).toBeVisible(); // full list loaded
  const box = page.getByLabel("Search by number, title or patron");
  const n = openBill.bill_number;
  await box.fill(`${n.slice(0, 2).toLowerCase()} ${n.slice(2)}`);
  await expect(page.getByRole("table").getByRole("link", { name: n, exact: true })).toBeVisible();

  const word = openBill.title_short.split(/[^A-Za-z]+/).find((w) => w.length > 5)!;
  await box.fill(word.toLowerCase());
  await expect(page.getByRole("table").getByRole("link", { name: n, exact: true })).toBeVisible();

  await box.fill("zzzzqqq");
  await expect(page.getByText("No bills match.")).toBeVisible();
  // While searching, the three lists step aside so the results follow the form.
  await expect(page.getByRole("heading", { name: "New this week" })).toHaveCount(0);
  await page.getByRole("button", { name: "Clear search and filters" }).click();
  await expect(box).toHaveValue("");

  await page.getByLabel("Chamber").selectOption("Senate");
  // Poll until React settles: the search box is deferred (useDeferredValue).
  const links = page.locator("tbody tr td:first-child a");
  await expect
    .poll(async () => {
      const numbers = await links.allTextContents();
      return numbers.length > 0 && numbers.every((x) => x.startsWith("SB"));
    })
    .toBe(true);
});

test("bill page shows the forecast, never 0% or 100%", async ({ page }, info) => {
  await page.goto(`/bill/${openBill.bill_number}`);
  await expect(page.getByRole("heading", { level: 1 })).toContainText(openBill.bill_number);
  await expect(page.getByText("chance of becoming law", { exact: true })).toBeVisible();
  await expect(page.getByText(/^The model expects about \d+ in \d+ bills like this to become law\.$/)).toBeVisible();
  const pct = await page.locator("text=/^(<1|>99|\\d{1,2})%$/").first().textContent();
  expect(pct).not.toMatch(/^(0|100)%$/);
  await expect(page.getByRole("heading", { name: "The path to becoming law" })).toBeVisible();
  await expect(page.getByRole("link", { name: /Legislative Information System/ })).toHaveAttribute(
    "href",
    `https://lis.virginia.gov/bill-details/20271/${openBill.bill_number}`,
  );
  await page.screenshot({ path: `screenshots/bill-${info.project.name}.png`, fullPage: true });
});

test("a bill with drivers explains itself, with the day it is true for", async ({ page }) => {
  test.skip(!withDrivers, "no drivers in this data (baseline)");
  await page.goto(`/bill/${withDrivers.bill_number}`);
  const card = page.getByRole("region", { name: "Why the model thinks this" });
  await expect(card).toBeVisible();
  await expect(card).toContainText(withDrivers.drivers.up[0].text);
  await expect(card).toContainText(/Factors as of \w{3} \d{1,2}, \d{4}\./);
  await expect(card).toContainText("These are patterns the model learned from past sessions, not causes.");
});

test("a decided bill shows its outcome instead of a probability", async ({ page }) => {
  test.skip(!decidedBill, "no decided bills in the data");
  await page.goto(`/bill/${decidedBill!.bill_number}`);
  await expect(page.getByText("chance of becoming law", { exact: true })).toHaveCount(0);
  await expect(page.getByText(/^(Did not pass|Became law|Merged into|Continued to)/)).toBeVisible();
});

test("an unknown bill number is a 404", async ({ page }, info) => {
  const response = await page.goto("/bill/HB999999");
  expect(response?.status()).toBe(404);
  await page.screenshot({ path: `screenshots/404-${info.project.name}.png` });
});

test("odds over time: a summary, the chart after the text, and the same data as a table", async ({ page }, info) => {
  // Prefer a bill with recorded actions on its line, so the markers are drawn too.
  const open = index.bills.filter((b) => b.p_law !== null).map((b) => read(`bills/${b.bill_number}.json`));
  const many =
    open.find((b) => b.trajectory.length > 2 && b.events.some((e: { date: string }) => e.date >= b.trajectory[0].date)) ??
    open.find((b) => b.trajectory.length > 2);
  test.skip(!many, "no bill with several forecasts");
  await page.goto(`/bill/${many!.bill_number}`);
  const section = page.getByRole("region", { name: "Odds over time" });
  await expect(section).toContainText(/^Odds over time\s*From \S+ on/);
  await expect(section.locator("svg").first()).toBeVisible(); // Plot draws after load
  // Day ticks only (no "12 PM"), and the last label fits inside the figure.
  const svg = section.locator("svg").first();
  const labels = svg.locator("[aria-label='x-axis tick label'] text");
  const texts = await labels.allTextContents();
  expect(texts.length).toBeGreaterThan(1);
  for (const t of texts) expect(t).not.toMatch(/AM|PM|:\d\d/);
  const box = (await svg.boundingBox())!;
  const last = (await labels.last().boundingBox())!;
  expect(last.x + last.width).toBeLessThanOrEqual(box.x + box.width + 0.5);
  await section.getByText("Forecasts and actions as a table").click();
  await expect(section.getByRole("table")).toBeVisible();
  await section.scrollIntoViewIfNeeded();
  await section.screenshot({ path: `screenshots/odds-chart-${info.project.name}.png` });
});

test("with fewer than 3 forecasts, the sentence and table stand in for the chart", async ({ page }) => {
  const few = index.bills.find((b) => b.p_law !== null && read(`bills/${b.bill_number}.json`).trajectory.length < 3);
  test.skip(!few, "every open bill has 3 or more forecasts");
  await page.goto(`/bill/${few!.bill_number}`);
  const section = page.getByRole("region", { name: "Odds over time" });
  await expect(section.getByRole("table")).toBeVisible();
  await expect(section.locator("svg")).toHaveCount(0);
});

test("follow says plainly that nothing is sent yet", async ({ page }, info) => {
  await page.goto(`/bill/${openBill.bill_number}`);
  await page.getByRole("button", { name: "Follow", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: `Follow ${openBill.bill_number}` });
  await expect(dialog).toBeVisible();
  await dialog.getByLabel("Email address").fill("reader@example.org");
  await dialog.getByRole("button", { name: "Follow" }).click();
  await expect(dialog.getByRole("status")).toHaveText("Email alerts are not available yet. Nothing was sent or stored.");
  await page.screenshot({ path: `screenshots/follow-${info.project.name}.png` });
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
});

test("a data issue can be reported by email until the form's endpoint exists", async ({ page }) => {
  await page.goto(`/bill/${openBill.bill_number}`);
  await page.getByRole("button", { name: "Report a data issue" }).click();
  const dialog = page.getByRole("dialog", { name: "Report a data issue" });
  await dialog.getByLabel("What is wrong").fill("The chief patron is listed wrong.");
  await dialog.getByRole("button", { name: "Send report" }).click();
  await expect(dialog.getByRole("link", { name: "Send it by email instead" })).toHaveAttribute(
    "href",
    new RegExp(`^mailto:.+subject=Data%20issue%3A%20${openBill.bill_number}&body=The%20chief`),
  );
});

test("robots, sitemap and the shared-link image", async ({ request }) => {
  const robots = await (await request.get("/robots.txt")).text();
  if (meta.preview) expect(robots).toMatch(/Disallow: \/\s*$/m);
  else expect(robots).toContain("Sitemap:");
  const sitemap = await (await request.get("/sitemap.xml")).text();
  expect(sitemap.match(/<loc>/g)?.length).toBe(index.bills.length + 1);
  const og = await request.get(`/bill/${openBill.bill_number}/opengraph-image`);
  expect(og.status()).toBe(200);
  expect(og.headers()["content-type"]).toBe("image/png");
  writeFileSync(path.join(__dirname, "../screenshots/og-bill.png"), await og.body());
});

// Every bill-page state, from the preview-only states page.
const STATES = [
  "open",
  "open-collapsed-drivers",
  "open-baseline",
  "open-carryover",
  "awaiting-crossover",
  "awaiting-governor",
  "enacted",
  "failed",
  "incorporated",
  "continued",
];

test.describe("bill page states", () => {
  test.skip(!meta.preview, "the states page exists only in previews");
  for (const state of STATES) {
    test(state, async ({ page }, info) => {
      await page.goto(`/preview/states/${state}`);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      const forecast = page.getByRole("region", { name: "Forecast" });
      if (state.startsWith("open")) {
        await expect(forecast).toContainText("chance of becoming law");
      } else {
        await expect(forecast).not.toContainText("chance of becoming law");
      }
      if (state.startsWith("awaiting")) {
        await expect(forecast).toContainText(/Awaiting/);
        await expect(forecast).not.toContainText(/Did not pass/);
      }
      if (state === "awaiting-governor") await expect(forecast).toContainText("becomes law without a signature");
      if (state === "open-collapsed-drivers") {
        const details = page.locator("details[data-placement=collapsed_below]");
        await expect(details).not.toHaveAttribute("open");
        await details.locator("summary").click();
        await expect(details).toContainText("Pushing the chance");
      }
      if (state === "open-baseline") await expect(page.getByText(/no step-by-step chances/)).toBeVisible();
      await page.screenshot({ path: `screenshots/state-${state}-${info.project.name}.png`, fullPage: true });
    });
  }

  test("the states page is not part of a published site", async () => {
    // Guard in the page itself; this documents the rule next to the tests that use the page.
    expect(meta.preview).not.toBeNull();
  });
});

// Freshness (D-52): the age is computed in the browser, so these tests set the browser's clock.
const generatedMs = Date.parse(status.generated_at_utc);

test("home says how long ago the data was updated, with no notice while fresh", async ({ page }) => {
  await page.clock.setFixedTime(generatedMs + 5 * 60_000);
  await page.goto("/");
  await expect(page.getByText("Updated 5 minutes ago")).toBeVisible();
  await expect(page.getByRole("status").filter({ hasText: "out of date" })).toHaveCount(0);
});

test("every page shows the stale notice once the data passes the threshold", async ({ page }, info) => {
  const minutes = status.stale_after_minutes + 1;
  await page.clock.setFixedTime(generatedMs + minutes * 60_000);
  await page.goto("/");
  const notice = page.getByRole("status").filter({ hasText: "out of date" });
  await expect(notice).toBeVisible();
  await expect(page.getByText(/^Updated \d+ (hours|days) ago$/)).toBeVisible();
  await page.screenshot({ path: `screenshots/stale-${info.project.name}.png`, fullPage: false });
  await page.goto(`/bill/${openBill.bill_number}`);
  await expect(notice).toBeVisible();
});
