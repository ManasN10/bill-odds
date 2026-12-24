"use client";
// Follow a bill by email (D-15). While alerts are switched off, submitting says plainly that
// nothing was sent or stored (lib/submit.ts); switched on, it starts the double opt-in.
import { useState } from "react";
import { currentVariant, track, visitorId } from "@/lib/analytics";
import { type SubmitResult, submitFollow } from "@/lib/submit";
import { Honeypot } from "../Honeypot";
import { Modal } from "../Modal";

const MESSAGE: Record<Exclude<SubmitResult, { ok: true }>["reason"], string> = {
  invalid: "Enter an email address such as name@example.org.",
  not_available: "Email alerts are not available yet. Nothing was sent or stored.",
  rate_limited: "Too many sign-ups from this connection. Please try again in an hour.",
  busy: "Today's sign-ups are full. Please try again tomorrow.",
  failed: "The sign-up did not go through. Please try again later.",
};

export function FollowButton({ billNumber }: { billNumber: string }) {
  const [email, setEmail] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [website, setWebsite] = useState("");
  return (
    <Modal
      title={`Follow ${billNumber}`}
      trigger={<>Follow</>}
      triggerClassName="rounded border border-slate-900 bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700"
      onOpen={() => track("follow_cta_clicked", { bill_number: billNumber, variant: currentVariant() })}
    >
        <form
          className="relative space-y-3"
          noValidate
          onSubmit={async (e) => {
            e.preventDefault();
            const variant = currentVariant();
            // Only a valid-looking address counts as a submission; the address itself is never sent to analytics.
            if (/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) track("follow_form_submitted", { bill_number: billNumber, variant });
            const r = await submitFollow({ email, billNumber, website, distinctId: visitorId() ?? undefined, variant: variant ?? undefined });
            setMessage(r.ok ? "Check your inbox and press the button in our email to confirm." : MESSAGE[r.reason]);
          }}
        >
          <p className="text-slate-700">
            Get an email when {billNumber} moves: a committee vote, a floor vote, the governor&rsquo;s action.
          </p>
          <div className="flex flex-col gap-1 text-sm">
            <label htmlFor="follow-email">Email address</label>
            <input
              id="follow-email"
              type="email"
              autoComplete="email"
              required
              className="rounded border border-slate-300 px-2 py-2 text-base"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>
          <Honeypot value={website} onChange={setWebsite} />
          <p className="text-xs text-slate-600">
            We keep only your email address and the bills you follow. Every email has a one-click unsubscribe link.
          </p>
          <button type="submit" className="rounded bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700">
            Follow
          </button>
          <p role="status" className="text-sm text-slate-800">
            {message}
          </p>
        </form>
    </Modal>
  );
}
