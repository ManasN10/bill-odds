// The Resend client against a fake fetch: the request it builds and how it reads failures.
import { describe, expect, it } from "vitest";
import { MailError, resendMailer } from "./mailer";

const email = { to: "a@example.org", subject: "S", text: "T", html: "<p>T</p>", headers: { "List-Unsubscribe": "<https://x/u>" } };

describe("resendMailer", () => {
  it("sends the Idempotency-Key, the API key and the headers", async () => {
    const seen: { url: string; init: RequestInit }[] = [];
    const fake = (async (url: string, init: RequestInit) => {
      seen.push({ url, init });
      return new Response(JSON.stringify(url.endsWith("/batch") ? { data: [{ id: "e1" }] } : { id: "e0" }), { status: 200 });
    }) as unknown as typeof fetch;
    const m = resendMailer("re_test", "Bill Odds <a@b.org>", fake);
    expect(await m.send(email, "confirm-1-abc")).toEqual({ id: "e0" });
    expect(await m.batch([email], "digest-2027-01-12-1")).toEqual({ ids: ["e1"] });
    expect(seen[0].url).toBe("https://api.resend.com/emails");
    expect(seen[1].url).toBe("https://api.resend.com/emails/batch");
    const h = seen[1].init.headers as Record<string, string>;
    expect(h["Idempotency-Key"]).toBe("digest-2027-01-12-1");
    expect(h.Authorization).toBe("Bearer re_test");
    const body = JSON.parse(seen[1].init.body as string);
    expect(body[0]).toMatchObject({ from: "Bill Odds <a@b.org>", to: ["a@example.org"], headers: email.headers });
  });

  it("keeps calls 110 ms apart (under 10 a second)", async () => {
    const at: number[] = [];
    const fake = (async () => {
      at.push(Date.now());
      return new Response('{"id":"x"}');
    }) as unknown as typeof fetch;
    const m = resendMailer("k", "f", fake);
    await m.send(email, "1");
    await m.send(email, "2");
    expect(at[1] - at[0]).toBeGreaterThanOrEqual(100);
  });

  it("reads a timeout and a server error as retryable, a 422 as not, and never echoes the body", async () => {
    const slow = (async (_u: string, init: RequestInit) =>
      new Promise((_, reject) => init.signal?.addEventListener("abort", () => reject(init.signal?.reason)))) as unknown as typeof fetch;
    const e1 = await resendMailer("k", "f", slow, 20).send(email, "k").catch((e) => e);
    expect(e1).toBeInstanceOf(MailError);
    expect([e1.kind, e1.retryable]).toEqual(["timeout", true]);
    const status = (code: number) =>
      (async () => new Response('{"message":"a@example.org is invalid"}', { status: code })) as unknown as typeof fetch;
    const e2 = await resendMailer("k", "f", status(503)).send(email, "k").catch((e) => e);
    expect([e2.kind, e2.status, e2.retryable]).toEqual(["http", 503, true]);
    const e3 = await resendMailer("k", "f", status(422)).send(email, "k").catch((e) => e);
    expect([e3.retryable, e3.message]).toEqual([false, "mail http 422"]);
  });
});
