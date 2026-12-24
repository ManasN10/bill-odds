// Every number the site quotes from the model card must be in the model card (docs/MODEL_CARD.md).
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import * as quoted from "./modelCard";
import { METHOD_FACTS } from "./methodology";

const card = readFileSync(path.join(__dirname, "../../../docs/MODEL_CARD.md"), "utf8");
// Decimals, comma-grouped counts and plain integers of two or more digits; single digits ("5
// points", "3 or more") are too common to check meaningfully.
const NUMBER = /\d{1,3}(?:,\d{3})+|\d+\.\d+|\d{2,}/g;

function texts(): string[] {
  return [
    quoted.PRE_D57_NOTE,
    quoted.BACKTEST_OPTIMISM,
    quoted.SEEN_2026,
    quoted.REFLEXIVITY,
    quoted.CALIBRATION,
    ...quoted.VERSIONING,
    ...quoted.WEAK_SPOTS.flatMap((w) => [w.title, w.text]),
    ...METHOD_FACTS,
  ];
}

describe("quoted model-card numbers", () => {
  it.each(texts().map((t) => [t.slice(0, 60), t]))("%s", (_, text) => {
    for (const n of text.match(NUMBER) ?? []) {
      // Year ranges and decision ids are written with a hyphen in the card too.
      expect(card, `"${n}" is not in docs/MODEL_CARD.md`).toContain(n);
    }
  });
});
