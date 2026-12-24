// Sending email through Resend's HTTP API (D-15), with no SDK: two endpoints, a timeout, an
// Idempotency-Key on every call, and at most 10 requests a second. Tests use a fake Mailer.
import "server-only";

export type Email = {
  to: string;
  subject: string;
  text: string;
  html: string;
  headers: Record<string, string>;
};

export interface Mailer {
  // Resend remembers an Idempotency-Key for 24 hours: the same key returns the first result
  // instead of sending again, which is what makes a retry after a timeout safe.
  send(email: Email, idempotencyKey: string): Promise<{ id: string }>;
  batch(emails: Email[], idempotencyKey: string): Promise<{ ids: string[] }>;
}

export class MailError extends Error {
  constructor(
    readonly kind: "timeout" | "http" | "network",
    readonly status: number | null,
  ) {
    super(`mail ${kind}${status ? ` ${status}` : ""}`);
  }
  // Worth retrying with the same key: the request may or may not have gone through.
  get retryable(): boolean {
    return this.kind !== "http" || this.status === 429 || (this.status ?? 0) >= 500;
  }
}

const API = "https://api.resend.com";
const MIN_GAP_MS = 110; // under 10 requests a second

export function resendMailer(
  apiKey: string,
  from: string,
  fetchImpl: typeof fetch = fetch,
  timeoutMs = 10_000,
): Mailer {
  let last = 0;
  async function post(path: string, body: unknown, key: string): Promise<unknown> {
    const wait = last + MIN_GAP_MS - Date.now();
    if (wait > 0) await new Promise((r) => setTimeout(r, wait));
    last = Date.now();
    let res: Response;
    try {
      res = await fetchImpl(`${API}${path}`, {
        method: "POST",
        headers: { Authorization: `Bearer ${apiKey}`, "Content-Type": "application/json", "Idempotency-Key": key },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(timeoutMs),
      });
    } catch (e) {
      throw new MailError((e as Error).name === "TimeoutError" ? "timeout" : "network", null);
    }
    // The error body is never logged: it can repeat the recipient's address.
    if (!res.ok) throw new MailError("http", res.status);
    return res.json();
  }
  const shape = (e: Email) => ({ from, to: [e.to], subject: e.subject, text: e.text, html: e.html, headers: e.headers });
  return {
    async send(email, key) {
      const r = (await post("/emails", shape(email), key)) as { id: string };
      return { id: r.id };
    },
    async batch(emails, key) {
      const r = (await post("/emails/batch", emails.map(shape), key)) as { data: { id: string }[] };
      return { ids: r.data.map((d) => d.id) };
    },
  };
}
