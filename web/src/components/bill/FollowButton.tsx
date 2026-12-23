"use client";
// Follow a bill by email. The form is complete; the sign-up endpoint arrives in Phase 5, and
// until then submitting says plainly that nothing was sent or stored (lib/submit.ts).
import { useState } from "react";
import { submitFollow } from "@/lib/submit";
import { Modal } from "../Modal";

export function FollowButton({ billNumber }: { billNumber: string }) {
  const [email, setEmail] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  return (
    <Modal
      title={`Follow ${billNumber}`}
      trigger={<>Follow</>}
      triggerClassName="rounded border border-slate-900 bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700"
    >
        <form
          className="space-y-3"
          noValidate
          onSubmit={async (e) => {
            e.preventDefault();
            const r = await submitFollow({ email, billNumber });
            setMessage(
              r.ok
                ? "Check your inbox to confirm."
                : r.reason === "invalid"
                  ? "Enter an email address such as name@example.org."
                  : "Email alerts are not available yet. Nothing was sent or stored.",
            );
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
