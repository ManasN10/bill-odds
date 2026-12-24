// Contract test, website side (D-51). The Python side is tests/test_web_contract.py.
//
// 1. Each zod schema, exported to JSON Schema, has the same shape as the committed file in
//    contracts/web/: the same keys, the same required keys, the same nullability, enum values and
//    numeric bounds. A field renamed or retyped on one side only fails here.
// 2. The example payloads that Python generated (contracts/web/examples/) parse with zod.
// 3. Payloads that break the contract are rejected.
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { z } from "zod";
import { CONTRACTS, billIndex } from "./contract";

const CONTRACTS_DIR = path.resolve(__dirname, "../../../contracts/web");
const readJson = (file: string) => JSON.parse(readFileSync(path.join(CONTRACTS_DIR, file), "utf8"));

type Node = Record<string, unknown>;
// zod adds JavaScript's safe-integer limits to every z.int(); they are not part of the contract.
const SAFE = Number.MAX_SAFE_INTEGER;
const BOUNDS = ["minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "maxItems"] as const;

// Reduce a JSON Schema node to what the contract promises, resolving $ref and folding
// `anyOf: [X, null]` into "X, nullable". Both sides go through the same function.
function shape(node: Node, root: Node): unknown {
  if (typeof node.$ref === "string") {
    const name = node.$ref.split("/").pop() as string;
    return shape((root.$defs as Record<string, Node>)[name], root);
  }
  if (Array.isArray(node.anyOf)) {
    const options = node.anyOf as Node[];
    const nonNull = options.filter((o) => o.type !== "null");
    if (nonNull.length === 1 && options.length === 2) {
      return { nullable: true, of: shape(nonNull[0], root) };
    }
    return { anyOf: options.map((o) => shape(o, root)) };
  }
  // `type: ["string", "null"]` is another spelling of `anyOf: [string, null]`.
  if (Array.isArray(node.type) && node.type.includes("null") && node.type.length === 2) {
    const other = (node.type as string[]).find((t) => t !== "null");
    return { nullable: true, of: shape({ ...node, type: other }, root) };
  }
  if (node.const !== undefined) return { const: node.const };
  if (Array.isArray(node.enum)) return { enum: [...(node.enum as string[])].sort() };
  if (node.type === "object") {
    const props = (node.properties ?? {}) as Record<string, Node>;
    return {
      type: "object",
      closed: node.additionalProperties === false,
      required: [...((node.required as string[]) ?? [])].sort(),
      properties: Object.fromEntries(
        Object.keys(props)
          .sort()
          .map((k) => [k, shape(props[k], root)]),
      ),
    };
  }
  if (node.type === "array") {
    const out: Node = { type: "array", items: shape(node.items as Node, root) };
    if (node.maxItems !== undefined) out.maxItems = node.maxItems;
    return out;
  }
  const out: Node = { type: node.type };
  for (const b of BOUNDS) {
    const v = node[b];
    if (typeof v === "number" && Math.abs(v) < SAFE) out[b] = v;
  }
  // A string's format (date, date-time) is part of the contract: loosening a date to a plain
  // string must fail. Patterns are compared only where there is no format, because zod also
  // writes its own regex for each format and pydantic does not.
  if (typeof node.format === "string") out.format = node.format;
  if (typeof node.pattern === "string" && node.format === undefined) out.pattern = node.pattern;
  return out;
}

describe.each(Object.entries(CONTRACTS))("contract %s", (name, schema) => {
  it("has the same shape as the committed JSON Schema", () => {
    const committed = readJson(`${name}.schema.json`) as Node;
    const fromZod = z.toJSONSchema(schema, { io: "output" }) as Node;
    expect(shape(fromZod, fromZod)).toEqual(shape(committed, committed));
  });
});

it("notices a date field loosened to a plain string", () => {
  const committed = readJson("status.schema.json") as Node;
  const loosened = z.toJSONSchema(CONTRACTS.status.extend({ data_through_date: z.string() }), {
    io: "output",
  }) as Node;
  expect(shape(loosened, loosened)).not.toEqual(shape(committed, committed));
});

const EXAMPLES = {
  bill_open: CONTRACTS.bill,
  bill_resolved: CONTRACTS.bill,
  bill_awaiting: CONTRACTS.bill,
  bills_index: CONTRACTS.bills_index,
  home: CONTRACTS.home,
  committees: CONTRACTS.committees,
  committee: CONTRACTS.committee,
  legislators: CONTRACTS.legislators,
  legislator: CONTRACTS.legislator,
  scorecard: CONTRACTS.scorecard,
  meta: CONTRACTS.meta,
  status: CONTRACTS.status,
  digest: CONTRACTS.digest,
} as const;

describe.each(Object.entries(EXAMPLES))("example %s", (name, schema) => {
  it("parses with the zod schema", () => {
    expect(() => schema.parse(readJson(`examples/${name}.json`))).not.toThrow();
  });
});

describe("rejects payloads that break the contract", () => {
  const index = readJson("examples/bills_index.json");
  const row = index.bills[0];
  const missingKey = Object.fromEntries(Object.entries(row).filter(([k]) => k !== "patron_party"));
  it.each([
    ["a certain forecast", { ...row, p_law: 1 }],
    ["an unknown key", { ...row, extra: 1 }],
    ["a missing key", missingKey],
    ["a resolution's number", { ...row, bill_number: "HJ1" }],
  ])("%s", (_label, broken) => {
    expect(billIndex.safeParse({ ...index, bills: [broken] }).success).toBe(false);
  });
});
