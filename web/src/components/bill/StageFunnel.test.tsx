// The sentence under the funnel must be true: the steps multiply to the headline chance, except
// for a long shot whose product is under the 0.5% floor every published chance is kept above
// (the launch audit, D-67).
import { readFileSync } from "node:fs";
import path from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { billDetail } from "@/lib/contract";
import { StageFunnel, stageProduct } from "./StageFunnel";

const bill = billDetail.parse(JSON.parse(readFileSync(path.resolve(__dirname, "../../../../contracts/web/examples/bill_open.json"), "utf8")));

describe("the funnel's sentence", () => {
  it("names the product when it is the headline chance", () => {
    const probs = { p1: 0.5, p2: 0.8, p3: 0.9, p4: 0.95 };
    const html = renderToStaticMarkup(<StageFunnel bill={{ ...bill, stage_probabilities: probs, p_law: stageProduct(probs) }} />);
    expect(html).toContain("Multiplied together they give the overall chance of 34%.");
  });

  it("says when the product is under the floor and the headline is the floor", () => {
    const probs = { p1: 0.005, p2: 0.005, p3: 0.5, p4: 0.9 };
    expect(stageProduct(probs)).toBeLessThan(0.005);
    const html = renderToStaticMarkup(<StageFunnel bill={{ ...bill, stage_probabilities: probs, p_law: 0.005 }} />);
    expect(html).toContain("Multiplied together they give less than 0.5%; the site shows any chance that low as 1%.");
    expect(html).not.toContain("overall chance of 1%");
  });

  it("skips the steps already behind the bill", () => {
    expect(stageProduct({ p1: null, p2: null, p3: 0.5, p4: 0.8 })).toBeCloseTo(0.4);
  });
});
