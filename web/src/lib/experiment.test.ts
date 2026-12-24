// The experiment's assignment (D-14, D-64): 50/50 by visitor, stable, set before the first paint,
// and nothing at all for a visitor with Do Not Track.
import { randomUUID } from "node:crypto";
import { describe, expect, it } from "vitest";
import { assignVariant, headScript, trackingRefused } from "./experiment";

function runHead(script: string, opts: { dnt?: string; gpc?: boolean; hash?: string; stored?: Record<string, string> } = {}) {
  const store = new Map(Object.entries(opts.stored ?? {}));
  const attrs: Record<string, string> = {};
  const win = {
    localStorage: { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => store.set(k, v) },
    crypto: { randomUUID },
    doNotTrack: null,
  };
  const nav = { doNotTrack: opts.dnt ?? null, globalPrivacyControl: opts.gpc ?? false };
  const doc = { documentElement: { setAttribute: (k: string, v: string) => (attrs[k] = v) } };
  new Function("navigator", "window", "location", "document", script)(nav, win, { hash: opts.hash ?? "" }, doc);
  return { store, attrs };
}

describe("assignment", () => {
  it("splits visitors 50/50 and keeps each visitor in one variant", () => {
    const ids = Array.from({ length: 20_000 }, () => randomUUID());
    const tests = ids.filter((id) => assignVariant(id) === "test").length;
    expect(Math.abs(tests / ids.length - 0.5)).toBeLessThan(0.015);
    for (const id of ids.slice(0, 100)) expect(assignVariant(id)).toBe(assignVariant(id));
  });

  it("is the same in the head script as in the code", () => {
    for (let i = 0; i < 200; i++) {
      const id = randomUUID();
      const { attrs } = runHead(headScript(true), { stored: { bo_vid: id } });
      expect(attrs["data-why-card"]).toBe(assignVariant(id));
    }
  });
});

describe("the head script", () => {
  it("creates the visitor id once and sets the variant", () => {
    const first = runHead(headScript(true));
    const id = first.store.get("bo_vid")!;
    expect(id).toMatch(/^[0-9a-f-]{36}$/);
    expect(first.attrs["data-why-card"]).toBe(assignVariant(id));
    const again = runHead(headScript(true), { stored: { bo_vid: id } });
    expect(again.store.get("bo_vid")).toBe(id);
  });

  it("sets no variant while the experiment is off: everyone keeps the open card", () => {
    const { attrs, store } = runHead(headScript(false));
    expect(attrs).toEqual({});
    expect(store.has("bo_vid")).toBe(true); // analytics is on: it still has a visitor id
  });

  it("stores nothing and assigns nothing under Do Not Track or Global Privacy Control", () => {
    for (const opts of [{ dnt: "1" }, { gpc: true }]) {
      const { attrs, store } = runHead(headScript(true), opts);
      expect(attrs).toEqual({});
      expect(store.size).toBe(0);
    }
    expect(trackingRefused({ doNotTrack: "1" })).toBe(true);
    expect(trackingRefused({ doNotTrack: "0" })).toBe(false);
  });

  it("marks the owner's own devices with #internal", () => {
    expect(runHead(headScript(true), { hash: "#internal" }).store.get("bo_internal")).toBe("1");
  });

  it("leaves the default if storage is blocked", () => {
    const attrs: Record<string, string> = {};
    const throwing = { getItem: () => { throw new Error("blocked"); }, setItem: () => {} };
    new Function("navigator", "window", "location", "document", headScript(true))(
      { doNotTrack: null },
      { localStorage: throwing, crypto: { randomUUID } },
      { hash: "" },
      { documentElement: { setAttribute: (k: string, v: string) => (attrs[k] = v) } },
    );
    expect(attrs).toEqual({});
  });
});
