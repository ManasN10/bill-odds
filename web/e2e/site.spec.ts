// Smoke tests of the built site with the data in web/public/data/ (published, or a preview).
// Screenshots go to screenshots/<page>-<phone|desktop>.png for review at 390 and 1280 px.
import { expect, test } from "@playwright/test";
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import path from "node:path";

const DATA = path.join(__dirname, "../public/data");
const STATIC_PAGES = ["/committees", "/legislators", "/scorecard", "/methodology", "/download", "/about", "/privacy", "/status"];
const read = (f: string) => JSON.parse(readFileSync(path.join(DATA, f), "utf8"));
type Row = { bill_number: string; title_short: string; p_law: number | null; status: string; patron_party: string | null };
const index = read("bills/index.json") as { bills: Row[] };
const status = read("status.json") as { generated_at_utc: string; stale_after_minutes: number };
const meta = read("meta.json") as { preview: { note: string } | null; data_notice: string | null };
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

test("forecasts from the hourly bill file carry the owner's notice on every page", async ({ page }) => {
  test.skip(!meta.data_notice, "the as-of day came from the history file");
  for (const url of ["/", `/bill/${openBill.bill_number}`, "/methodology"]) {
    await page.goto(url);
    await expect(page.getByRole("note", { name: "Data notice" })).toHaveText(meta.data_notice!);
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

test("a bill awaiting its committee referral says so, and others do not", async ({ page }) => {
  const details = readdirSync(path.join(DATA, "bills"))
    .filter((f) => f !== "index.json")
    .map((f) => read(`bills/${f}`));
  const pending = details.find((b) => b.status === "open" && b.stage === 0 && b.committee === null);
  const assigned = details.find((b) => b.committee !== null);
  test.skip(!pending, "no bill awaiting referral in this data");
  await page.goto(`/bill/${pending.bill_number}`);
  await expect(page.getByTestId("referral-pending")).toContainText("Not assigned yet.");
  await expect(page.getByTestId("referral-pending")).toContainText("does not use any committee information");
  if (assigned) {
    await page.goto(`/bill/${assigned.bill_number}`);
    await expect(page.getByTestId("referral-pending")).toHaveCount(0);
  }
});

test("a decided bill shows its outcome instead of a probability", async ({ page }) => {
  test.skip(!decidedBill, "no decided bills in the data");
  await page.goto(`/bill/${decidedBill!.bill_number}`);
  await expect(page.getByText("chance of becoming law", { exact: true })).toHaveCount(0);
  // .first(): an enacted bill also shows "Became law" as its stage label, after the outcome line.
  await expect(page.getByText(/^(Did not pass|Became law|Merged into|Continued to)/).first()).toBeVisible();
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
  const labels = svg.locator("[data-mark='x-axis tick label'] text");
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
  // With alerts switched off at build time, the address never leaves the browser.
  const posted: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST") posted.push(r.url());
  });
  await page.goto(`/bill/${openBill.bill_number}`);
  await page.getByRole("button", { name: "Follow", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: `Follow ${openBill.bill_number}` });
  await expect(dialog).toBeVisible();
  await dialog.getByLabel("Email address").fill("reader@example.org");
  await dialog.getByRole("button", { name: "Follow" }).click();
  await expect(dialog.getByRole("status")).toHaveText("Email alerts are not available yet. Nothing was sent or stored.");
  expect(posted).toEqual([]);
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

test("the status page shows the run's own numbers, and says what is not measured yet", async ({ page }, info) => {
  const status = read("status.json");
  const meta = read("meta.json");
  await page.goto("/status");
  await expect(page.getByRole("heading", { name: "Pipeline status", level: 1 })).toBeVisible();
  await expect(page.getByRole("table", { name: /Each LIS file/ }).locator("tbody tr")).toHaveCount(status.lis_files.length);
  if (meta.preview) await expect(page.getByRole("heading", { name: "No live run has published yet" })).toBeVisible();
  if (!status.pipeline_lag) await expect(page.getByText("Not measured yet.")).toBeVisible();
  else await expect(page.getByText(`over ${status.pipeline_lag.n_deploys}`)).toBeVisible();
  // D-66: step times, the 7-day history and rows per table, or a plain empty state for each
  if (status.stages.length === 0) await expect(page.getByText("Not recorded for this run. Only the scheduled")).toBeVisible();
  else await expect(page.getByRole("table", { name: "Seconds per step of this run" }).locator("tbody tr")).toHaveCount(status.stages.length);
  if (status.history.length === 0) await expect(page.getByText("No live run has been recorded yet.")).toBeVisible();
  else await expect(page.getByRole("table", { name: /Live runs per day/ }).locator("tbody tr")).toHaveCount(status.history.length);
  if (status.tables.length === 0) await expect(page.getByText("Not recorded for this run.", { exact: true })).toBeVisible();
  else await expect(page.getByText(`The ${status.tables.length} tables this run scored from`)).toBeVisible();
  await page.screenshot({ path: `screenshots/status-${info.project.name}.png`, fullPage: true });
});

test("with alerts off, the endpoints store nothing and the link pages say so", async ({ page, request }) => {
  const sub = await request.post("/api/subscribe", { data: { email: "a@example.org", follows: [{ kind: "bill", key: "HB1" }] } });
  expect(sub.status()).toBe(503);
  expect(await sub.json()).toEqual({ ok: false, reason: "not_available" });
  expect((await request.post("/api/report-error", { data: {} })).status()).toBe(503);
  expect((await request.post("/api/cron/digest")).status()).toBe(503);
  const token = "t".repeat(43);
  await page.goto(`/unsubscribe?token=${token}`);
  await expect(page.getByRole("heading", { name: "Unsubscribe", level: 1 })).toBeVisible();
  await expect(page.getByText("Email alerts are not available yet")).toBeVisible();
  await page.goto(`/confirm?token=${token}`);
  await expect(page.getByRole("heading", { name: "Email alerts are not available yet", level: 1 })).toBeVisible();
});

test("opening an unsubscribe or confirmation link never acts on it (mail scanners)", async ({ request }) => {
  const token = "t".repeat(43);
  for (const route of ["unsubscribe", "confirm"]) {
    const r = await request.get(`/api/${route}?token=${token}`, { maxRedirects: 0 });
    expect(r.status()).toBe(303);
    expect(new URL(r.headers().location).pathname + new URL(r.headers().location).search).toBe(`/${route}?token=${token}`);
  }
  const page = await (await request.get(`/unsubscribe?token=${token}`)).text();
  expect(page).toContain('name="referrer" content="no-referrer"');
  expect(page).toContain('content="noindex, nofollow"');
});

test("robots, sitemap and the shared-link image", async ({ request }) => {
  const robots = await (await request.get("/robots.txt")).text();
  if (meta.preview) expect(robots).toMatch(/Disallow: \/\s*$/m);
  else expect(robots).toContain("Sitemap:");
  const sitemap = await (await request.get("/sitemap.xml")).text();
  const nCommittees = (read("committees.json") as { committees: unknown[] }).committees.length;
  const nMembers = (read("legislators.json") as { members: unknown[] }).members.length;
  // Home, the listing pages, every committee, every member and every bill.
  expect(sitemap.match(/<loc>/g)?.length).toBe(1 + STATIC_PAGES.length + nCommittees + nMembers + index.bills.length);
  for (const p of STATIC_PAGES) expect(sitemap).toContain(`${p}</loc>`);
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
});

test("the states page exists only in a preview build", async ({ request }) => {
  // With published data (meta.preview null) the page builds no params and its guard 404s,
  // so readers can never reach a made-up state. Run in both modes (part 5).
  expect((await request.get("/preview/states/open")).status()).toBe(meta.preview ? 200 : 404);
  expect((await request.get("/preview/states/no-such-state")).status()).toBe(404);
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

// ---------------------------------------------------------------- committees and legislators
type Season = { session_year: number; n_bills_referred: number; n_killed: number; kill_rate: number | null };
const committees = read("committees.json") as {
  comparison_year: number;
  committees: { id: string; name: string; comparison: Season | null }[];
};
type MemberSeasonRow = { n_bills: number; n_m4: number; rate_m4: number | null };
const legislators = read("legislators.json") as {
  min_bills_to_rank: number;
  comparison_year: number;
  members: { id: string; name: string; comparison: MemberSeasonRow | null }[];
};
const share = (r: number) => `${Math.floor(r * 100 + 0.5)}%`;

test("the site's menu reaches committees and legislators, and no topic pages", async ({ page }) => {
  await page.goto("/");
  const nav = page.getByRole("navigation", { name: "Site" });
  await expect(nav.getByRole("link")).toHaveText(["Bills", "Committees", "Legislators", "Scorecard", "Methodology"]);
  await expect(page.getByRole("link", { name: /topic/i })).toHaveCount(0);
});

test("committees: a chart after the text, and a sortable table with counts beside rates", async ({ page }, info) => {
  await page.goto("/committees");
  await expect(page.getByText(/\bkill/i)).toHaveCount(0); // "stopped in committee", never "killed"
  await expect(page.getByRole("heading", { level: 1, name: "Committees" })).toBeVisible();
  await expect(page.getByRole("img", { name: /Scatter plot of \d+ committees/ }).locator("svg").first()).toBeVisible();
  const table = page.getByRole("table");
  await expect(table.locator("tbody tr")).toHaveCount(committees.committees.length);
  // The busiest committee shows its kill rate as the mart has it, with its count.
  const busiest = [...committees.committees]
    .filter((c) => c.comparison?.kill_rate != null)
    .sort((a, b) => b.comparison!.n_bills_referred - a.comparison!.n_bills_referred)[0];
  const s = busiest.comparison!;
  await expect(table.getByRole("row", { name: new RegExp(`^${busiest.name}`) }) /* anchored: "Appropriations" is inside "Finance and Appropriations" */).toContainText(
    `${share(s.kill_rate!)} (${s.n_killed} of ${s.n_bills_referred})`,
  );
  // Sorting by "Killed" puts the highest kill rate first.
  await table.getByRole("button", { name: /Stopped in committee/ }).click();
  await expect(table.getByRole("columnheader", { name: /Stopped in committee/ })).toHaveAttribute("aria-sort", "descending");
  const top = [...committees.committees].sort((a, b) => (b.comparison?.kill_rate ?? -1) - (a.comparison?.kill_rate ?? -1))[0];
  await expect(table.locator("tbody tr").first()).toContainText(top.name);
  await page.screenshot({ path: `screenshots/committees-${info.project.name}.png`, fullPage: true });
});

test("a committee page has its bills now, the last short session and its history", async ({ page }, info) => {
  const c = committees.committees.find((x) => x.id === "senate-finance-and-appropriations") ?? committees.committees[0];
  await page.goto(`/committees/${c.id}`);
  await expect(page.getByRole("heading", { level: 1 })).toContainText(c.name);
  await expect(page.getByRole("heading", { name: "Now" })).toBeVisible();
  await expect(page.getByRole("heading", { name: new RegExp(`In ${committees.comparison_year}`) })).toBeVisible();
  await expect(page.getByRole("heading", { name: /Every session since/ })).toBeVisible();
  await page.screenshot({ path: `screenshots/committee-${info.project.name}.png`, fullPage: true });
});

test("legislators: members with fewer than 10 bills are never ranked", async ({ page }, info) => {
  await page.goto("/legislators");
  const table = page.getByRole("table");
  await expect(table.locator("tbody tr")).toHaveCount(legislators.members.length);
  // Sorted by name by default, with the note that rates are not a measure of skill.
  const byName = [...legislators.members].sort((a, b) => a.name.localeCompare(b.name));
  await expect(table.locator("tbody tr").first()).toContainText(byName[0].name);
  await expect(page.getByText(/majority party usually pass more often, so these rates are not a measure of skill/)).toBeVisible();
  await table.getByRole("button", { name: /Became law/ }).click();
  const min = legislators.min_bills_to_rank;
  const ranked = legislators.members.filter((m) => (m.comparison?.n_bills ?? 0) >= min);
  const rankedBody = table.locator("tbody").first();
  await expect(rankedBody.locator("tr")).toHaveCount(ranked.length);
  const best = [...ranked].sort((a, b) => b.comparison!.rate_m4! - a.comparison!.rate_m4! || a.name.localeCompare(b.name))[0];
  await expect(rankedBody.locator("tr").first()).toContainText(best.name);
  await expect(rankedBody.locator("tr").first()).toContainText(
    `${share(best.comparison!.rate_m4!)} (${best.comparison!.n_m4} of ${best.comparison!.n_bills})`,
  );
  await expect(table.getByRole("rowheader", { name: new RegExp(`Not ranked: fewer than ${min} bills`) })).toBeVisible();
  // Filters narrow the list.
  await page.getByLabel("Chamber").selectOption("Senate");
  await expect(page.getByText(/^\d+ of \d+ members/)).toContainText(
    `${legislators.members.filter((m) => (read(`legislators/${m.id}.json`) as { chamber: string }).chamber === "Senate").length} of`,
  );
  await page.getByLabel("Chamber").selectOption("");
  await page.screenshot({ path: `screenshots/legislators-${info.project.name}.png`, fullPage: false });
});

test("a member page shows every rate with its bill count", async ({ page }, info) => {
  const m = legislators.members.find((x) => (x.comparison?.n_bills ?? 0) >= legislators.min_bills_to_rank)!;
  await page.goto(`/legislators/${m.id}`);
  await expect(page.getByRole("heading", { level: 1, name: m.name })).toBeVisible();
  const s = m.comparison!;
  await expect(page.getByRole("row", { name: /Became law/ }).first()).toContainText(`(${s.n_m4} of ${s.n_bills})`);
  await expect(page.getByText(/simplified version of the Legislative Effectiveness Score/)).toBeVisible();
  const detail = read(`legislators/${m.id}.json`) as { party: string | null; comparison: { party_median_rate_m4: number | null } };
  if (detail.party && detail.comparison.party_median_rate_m4 !== null) {
    await expect(page.getByRole("columnheader", { name: `${detail.party} median` })).toBeVisible();
    await expect(page.getByRole("row", { name: /Became law/ }).first()).toContainText(share(detail.comparison.party_median_rate_m4));
  }
  await page.screenshot({ path: `screenshots/legislator-${info.project.name}.png`, fullPage: true });
  // A member with too few bills gets the rates but no comparison.
  const few = legislators.members.find((x) => x.comparison && x.comparison.n_bills > 0 && x.comparison.n_bills < legislators.min_bills_to_rank);
  if (few) {
    await page.goto(`/legislators/${few.id}`);
    await expect(page.getByText(/the rates are shown but not compared or ranked/)).toBeVisible();
  }
});

// ---------------------------------------------------------------- part 4: scorecard and the rest
const card = read("scorecard.json") as {
  test: { checkpoints: { checkpoint: string; brier: { value: number }; brier_b3: number; verdict: string }[] };
};

test("scorecard: the 2026 test as logged, the pre-fix note, a chart and its table", async ({ page }, info) => {
  await page.goto("/scorecard");
  await expect(page.getByRole("heading", { level: 1, name: "Scorecard" })).toBeVisible();
  const test2026 = page.getByRole("table", { name: /2026 test by checkpoint/ });
  for (const c of card.test.checkpoints) {
    await expect(test2026).toContainText(`${c.brier.value.toFixed(4)} / ${c.brier_b3.toFixed(4)}`);
  }
  await expect(page.getByText(/before a fix to how training rows treat/)).toBeVisible();
  await expect(page.getByText(/somewhat optimistic/)).toBeVisible();
  await expect(page.getByText(/aggregate 2026 outcomes .* were seen in early data checks/)).toBeVisible();
  await expect(page.getByRole("table", { name: "By chamber of origin" })).toBeVisible();
  await expect(page.getByText("over 5 points", { exact: true }).first()).toBeVisible();
  await expect(page.getByRole("img", { name: /Reliability diagram/ }).locator("svg").first()).toBeVisible();
  // Changing the checkpoint changes every view.
  await page.getByText("At filing", { exact: true }).first().click();
  await expect(page.getByRole("table", { name: /At filing, 2026 test/ })).toBeVisible();
  await page.getByText(/^Backtest \d{4}-\d{4}$/).click();
  await expect(page.getByRole("table", { name: /At filing, backtest/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Known weak spots" })).toBeVisible();
  await page.screenshot({ path: `screenshots/scorecard-${info.project.name}.png`, fullPage: true });
});

test("methodology explains the machine learning and says no AI summaries are shown", async ({ page }, info) => {
  await page.goto("/methodology");
  await expect(page.getByRole("heading", { name: "How machine learning is used" })).toBeVisible();
  await expect(page.getByText("No AI-written summaries are shown yet.")).toBeVisible();
  await expect(page.getByText(/aggregate 2026 outcomes .* were seen in early data checks/)).toBeVisible();
  for (const h of ["Calibration", "Limitations", "Versions, corrections and provenance"]) {
    await expect(page.getByRole("heading", { name: h, exact: true })).toBeVisible();
  }
  await expect(page.getByText(/gh attestation verify/)).toBeVisible();
  await expect(page.getByText(/patterns the model learned from past sessions, not causes/)).toBeVisible();
  await page.screenshot({ path: `screenshots/methodology-${info.project.name}.png`, fullPage: true });
});

test("download: the file, its checksum, and a dictionary matching its header", async ({ page, request }, info) => {
  const m = read("meta.json") as { download: { path: string; sha256: string; rows: number } };
  await page.goto("/download");
  await expect(page.getByText(m.download.sha256)).toBeVisible();
  const link = page.getByRole("link", { name: /^Download bill_odds_/ });
  const res = await request.get((await link.getAttribute("href"))!);
  expect(res.status()).toBe(200);
  const body = await res.body();
  const { createHash } = await import("node:crypto");
  expect(createHash("sha256").update(body).digest("hex")).toBe(m.download.sha256);
  const header = body.toString("utf8").split("\n")[0].split(",");
  const dictionary = await page.getByRole("table", { name: /Columns of the forecasts file/ }).locator("tbody th").allTextContents();
  expect(dictionary).toEqual(header);
  await page.screenshot({ path: `screenshots/download-${info.project.name}.png`, fullPage: true });
  await expect(page.getByText(/does not cover bill titles, patron names or any other text from the Legislative Information System/)).toBeVisible();
});

test("about and privacy are reachable from every page's footer", async ({ page }, info) => {
  await page.goto("/");
  await page.getByRole("contentinfo").getByRole("link", { name: "Privacy" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Privacy" })).toBeVisible();
  await expect(page.getByText(/No accounts, no cookies, no advertising and no analytics/)).toBeVisible();
  await page.screenshot({ path: `screenshots/privacy-${info.project.name}.png`, fullPage: true });
  await page.getByRole("contentinfo").getByRole("link", { name: "About" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "About" })).toBeVisible();
  await page.screenshot({ path: `screenshots/about-${info.project.name}.png`, fullPage: true });
});
