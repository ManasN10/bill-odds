// Both placements of the experiment are in the page when it is on, and CSS picks one before the
// first paint (no layout shift); off, the page is exactly one placement, the open card.
import { readFileSync } from "node:fs";
import path from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { billDetail } from "@/lib/contract";
import { BillView } from "./BillView";

const bill = billDetail.parse(JSON.parse(readFileSync(path.resolve(__dirname, "../../../../contracts/web/examples/bill_open.json"), "utf8")));
const count = (html: string, s: string) => html.split(s).length - 1;

describe("the why-card experiment on a bill page", () => {
  it("off: one open card and no collapsed copy", () => {
    const html = renderToStaticMarkup(<BillView bill={bill} contactEmail="x@example.org" />);
    expect(count(html, 'data-why-body="card_below_forecast"')).toBe(1);
    expect(count(html, 'data-why-body="collapsed_below"')).toBe(0);
    expect(html).not.toContain("why-control");
  });

  it("on: both placements, wrapped for the CSS that picks one", () => {
    const html = renderToStaticMarkup(<BillView bill={bill} contactEmail="x@example.org" experiment />);
    expect(count(html, 'class="why-test"')).toBe(1);
    expect(count(html, 'class="why-control"')).toBe(1);
    expect(count(html, 'id="drivers-heading"')).toBe(1); // no duplicate ids
    const css = readFileSync(path.resolve(__dirname, "../../app/globals.css"), "utf8");
    expect(css).toMatch(/\.why-control \{\s*display: none;/);
    expect(css).toMatch(/html\[data-why-card="control"\] \.why-control \{\s*display: block;/);
    expect(css).toMatch(/html\[data-why-card="control"\] \.why-test \{\s*display: none;/);
  });

  it("no explanation: neither placement leaves an empty box", () => {
    const html = renderToStaticMarkup(<BillView bill={{ ...bill, drivers: null }} contactEmail="x@example.org" experiment />);
    expect(html).not.toContain("why-test");
    expect(html).not.toContain("why-control");
  });
});
