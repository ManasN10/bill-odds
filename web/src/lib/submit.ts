// Where the follow form and the data-issue form send their data. The endpoints arrive in Phase 5
// (Neon Postgres and Resend); until then both answer "not available" without sending anything,
// so no email address leaves the reader's browser. Only these two functions change in Phase 5.
export type SubmitResult = { ok: true } | { ok: false; reason: "not_available" | "invalid" };

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export async function submitFollow(input: { email: string; billNumber: string }): Promise<SubmitResult> {
  if (!EMAIL.test(input.email.trim())) return { ok: false, reason: "invalid" };
  return { ok: false, reason: "not_available" };
}

export async function submitDataIssue(input: { billNumber: string; message: string }): Promise<SubmitResult> {
  if (input.message.trim().length < 5) return { ok: false, reason: "invalid" };
  return { ok: false, reason: "not_available" };
}

// The fallback for a data issue until the endpoint exists: an email the reader sends themselves.
export function dataIssueMailto(contact: string, billNumber: string, message: string, pageUrl: string): string {
  const subject = `Data issue: ${billNumber}`;
  const body = `${message.trim()}\n\nPage: ${pageUrl}`;
  return `mailto:${contact}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
}
