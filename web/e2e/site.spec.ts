// Smoke tests of the built site with the real published data (web/public/data/).
import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import path from "node:path";

const index = JSON.parse(
  readFileSync(path.join(__dirname, "../public/data/bills/index.json"), "utf8"),
) as { bills: { bill_number: string; title_short: string; p_law: number | null }[] };
const status = JSON.parse(
  readFileSync(path.join(__dirname, "../public/data/status.json"), "utf8"),
) as { generated_at_utc: string; stale_after_minutes: number };
const openBill = index.bills.find((b) => b.p_law !== null)!;
const decidedBill = index.bills.find((b) => b.p_law === null);

test("home lists bills and loads the full index for search", async ({ page }, info) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByText(`${index.bills.length} bills`, { exact: true })).toBeVisible();
  // No accuracy claim before the scorecard exists (invariant 4).
  await expect(page.locator('meta[name="description"]')).toHaveAttribute(
    "content",
    /^Probabilities that Virginia House and Senate bills/,
  );
  await page.screenshot({ path: `screenshots/home-${info.project.name}.png`, fullPage: false });

  // Search by number, typed loosely: "hb 0012" style input still finds the bill.
  const n = openBill.bill_number;
  await page.getByLabel("Search by number or title").fill(`${n.slice(0, 2).toLowerCase()} ${n.slice(2)}`);
  await expect(page.getByRole("link", { name: n, exact: true })).toBeVisible();

  // Filter by chamber: only that chamber's bills remain.
  await page.getByLabel("Search by number or title").fill("");
  await page.getByLabel("Chamber").selectOption("Senate");
  // Poll until React settles: the search box is deferred (useDeferredValue), so for a moment the
  // old search text and the new chamber can both apply and match nothing.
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
  await expect(page.getByText("chance of becoming law")).toBeVisible();
  const pct = await page.locator("text=/^(<1|>99|\\d{1,2})%$/").first().textContent();
  expect(pct).not.toMatch(/^(0|100)%$/);
  await expect(page.getByRole("link", { name: /Legislative Information System/ })).toHaveAttribute(
    "href",
    `https://lis.virginia.gov/bill-details/20271/${openBill.bill_number}`,
  );
  await page.screenshot({ path: `screenshots/bill-${info.project.name}.png`, fullPage: true });
});

test("a decided bill shows its outcome instead of a probability", async ({ page }) => {
  test.skip(!decidedBill, "no decided bills in the data");
  await page.goto(`/bill/${decidedBill!.bill_number}`);
  await expect(page.getByText("chance of becoming law")).toHaveCount(0);
  await expect(page.getByText(/Did not pass|Became law|Merged into|Continued to/)).toBeVisible();
});

test("an unknown bill number is a 404", async ({ page }) => {
  const response = await page.goto("/bill/HB999999");
  expect(response?.status()).toBe(404);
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
