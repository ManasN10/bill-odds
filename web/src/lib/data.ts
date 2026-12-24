// Typed loaders for the pipeline's JSON (D-51). They run in Server Components: at build time for
// the home page and the prerendered bill pages, and on a bill page's first visit for the rest
// (next.config.ts ships public/data/ with the server function for that).
//
// Each file is parsed with its zod schema from contract.ts. A missing or malformed file throws,
// so the build fails and the last good deploy stays live (invariant 9: fail loud).
import { access, readFile } from "node:fs/promises";
import path from "node:path";
import { cache } from "react";
import type { z } from "zod";
import { billDetail, billIndex, committeeDetail, committees, home, legislators, memberDetail, meta, scorecard, status } from "./contract";

const DATA_DIR = path.join(process.cwd(), "public", "data");

async function load<T extends z.ZodType>(relPath: string, schema: T): Promise<z.output<T>> {
  const file = path.join(DATA_DIR, relPath);
  let text: string;
  try {
    text = await readFile(file, "utf8");
  } catch {
    throw new Error(
      `Missing ${file}. Generate the data first: uv run python -m model.publish (from the repo root).`,
    );
  }
  const parsed = schema.safeParse(JSON.parse(text));
  if (!parsed.success) {
    throw new Error(`${relPath} breaks the data contract:\n${parsed.error.message}`);
  }
  return parsed.data;
}

// cache(): a page and its metadata ask for the same file; read and parse it once per render.
export const getIndex = cache(() => load("bills/index.json", billIndex));
export const getMeta = cache(() => load("meta.json", meta));
export const getStatus = cache(() => load("status.json", status));
export const getHome = cache(() => load("home.json", home));
export const getCommittees = cache(() => load("committees.json", committees));
export const getLegislators = cache(() => load("legislators.json", legislators));
export const getScorecard = cache(() => load("scorecard.json", scorecard));
// The bill number comes from the URL, so it is checked against the contract's pattern before it
// becomes part of a file path (no "../" tricks). Unknown bills return null, and the page 404s.
const BILL_NUMBER = /^(HB|SB)[1-9][0-9]*$/;

export const getBill = cache(async (billNumber: string) => {
  if (!BILL_NUMBER.test(billNumber)) return null;
  try {
    await access(path.join(DATA_DIR, "bills", `${billNumber}.json`));
  } catch {
    return null;
  }
  return load(`bills/${billNumber}.json`, billDetail);
});

// Committee and member ids are URL slugs; only ids the listing names are read, so a URL can
// never reach a file the pipeline did not write.
export const getCommittee = cache(async (id: string) => {
  const list = await getCommittees();
  if (!list.committees.some((c) => c.id === id)) return null;
  return load(`committees/${id}.json`, committeeDetail);
});

export const getLegislator = cache(async (id: string) => {
  const list = await getLegislators();
  if (!list.members.some((m) => m.id === id)) return null;
  return load(`legislators/${id}.json`, memberDetail);
});
