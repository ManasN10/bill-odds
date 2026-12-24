// Where the follow form and the data-issue form send their data (D-15). Each form sends only
// when its switch was on when the site was built (NEXT_PUBLIC_ALERTS, NEXT_PUBLIC_ERROR_REPORTS).
// Off, they answer "not available" without sending anything, so no email address leaves the
// reader's browser; that is the state until the owner turns alerts on.
export type SubmitResult =
  | { ok: true }
  | { ok: false; reason: "not_available" | "invalid" | "rate_limited" | "busy" | "failed" };

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

type Options = { enabled?: boolean; fetchImpl?: typeof fetch };

const ALERTS_ON = process.env.NEXT_PUBLIC_ALERTS === "on";
const REPORTS_ON = process.env.NEXT_PUBLIC_ERROR_REPORTS === "on";

async function post(url: string, body: unknown, fetchImpl: typeof fetch): Promise<SubmitResult> {
  try {
    const res = await fetchImpl(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = (await res.json().catch(() => ({}))) as { ok?: boolean; reason?: string };
    if (res.ok && data.ok) return { ok: true };
    const known = ["not_available", "invalid", "rate_limited", "busy"] as const;
    const reason = known.find((r) => r === data.reason) ?? "failed";
    return { ok: false, reason };
  } catch {
    return { ok: false, reason: "failed" };
  }
}

export async function submitFollow(
  input: { email: string; billNumber: string; website?: string; distinctId?: string; variant?: "control" | "test" },
  { enabled = ALERTS_ON, fetchImpl = fetch }: Options = {},
): Promise<SubmitResult> {
  if (!EMAIL.test(input.email.trim())) return { ok: false, reason: "invalid" };
  if (!enabled) return { ok: false, reason: "not_available" };
  return post(
    "/api/subscribe",
    {
      email: input.email.trim(),
      follows: [{ kind: "bill", key: input.billNumber }],
      website: input.website || undefined,
      distinct_id: input.distinctId,
      variant: input.variant,
    },
    fetchImpl,
  );
}

export const ISSUE_CATEGORIES = {
  status: "Its status or stage",
  outcome: "Its outcome",
  patron: "A patron",
  text: "Its title or summary",
  other: "Something else",
} as const;
export type IssueCategory = keyof typeof ISSUE_CATEGORIES;

export async function submitDataIssue(
  input: { billNumber: string; message: string; category?: IssueCategory; pagePath?: string; website?: string },
  { enabled = REPORTS_ON, fetchImpl = fetch }: Options = {},
): Promise<SubmitResult> {
  const message = input.message.trim();
  if (message.length < 5 || message.length > 2000) return { ok: false, reason: "invalid" };
  if (!enabled) return { ok: false, reason: "not_available" };
  return post(
    "/api/report-error",
    {
      bill_number: input.billNumber,
      category: input.category ?? "other",
      message,
      page_url: input.pagePath ?? `/bill/${input.billNumber}`,
      website: input.website || undefined,
    },
    fetchImpl,
  );
}

// The fallback for a data issue while reports are off: an email the reader sends themselves.
export function dataIssueMailto(contact: string, billNumber: string, message: string, pageUrl: string): string {
  const subject = `Data issue: ${billNumber}`;
  const body = `${message.trim()}\n\nPage: ${pageUrl}`;
  return `mailto:${contact}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
}
