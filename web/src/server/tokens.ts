// Tokens and hashes. The database stores only SHA-256 hashes of tokens, so a copy of it cannot
// confirm or unsubscribe anyone; rate limits key on salted hashes, never on an address or an IP.
import "server-only";
import { createHash, createHmac, randomBytes, timingSafeEqual } from "node:crypto";

export function randomToken(): string {
  return randomBytes(32).toString("base64url");
}

export function sha256(s: string): string {
  return createHash("sha256").update(s).digest("hex");
}

export function saltedHash(salt: string, kind: "ip" | "email", value: string): string {
  return createHmac("sha256", salt).update(`${kind}:${value.trim().toLowerCase()}`).digest("hex");
}

// The unsubscribe token: derived, not stored, so every digest can carry it.
export function unsubscribeToken(secret: string, subscriberId: string | number, nonce: string): string {
  return createHmac("sha256", secret).update(`unsubscribe:${subscriberId}:${nonce}`).digest("base64url");
}

// Constant-time comparison for the cron Bearer token.
export function sameSecret(given: string, expected: string): boolean {
  const a = Buffer.from(sha256(given));
  const b = Buffer.from(sha256(expected));
  return timingSafeEqual(a, b);
}

// A token must look like one before it reaches the database.
export function plausibleToken(t: unknown): t is string {
  return typeof t === "string" && /^[A-Za-z0-9_-]{32,64}$/.test(t);
}
