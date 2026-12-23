"use client";
// "Report a data issue": a short form about this bill's page. Until the Phase 5 endpoint exists,
// submitting offers to send the report by email instead (the reader's own mail app).
import { useState } from "react";
import { dataIssueMailto, submitDataIssue } from "@/lib/submit";
import { Modal } from "../Modal";

export function ReportIssue({ billNumber, contactEmail }: { billNumber: string; contactEmail: string }) {
  const [text, setText] = useState("");
  const [state, setState] = useState<"idle" | "invalid" | "fallback" | "sent">("idle");
  return (
    <Modal
      title="Report a data issue"
      trigger={<>Report a data issue</>}
      triggerClassName="text-sm text-slate-700 underline hover:text-slate-900"
    >
        <form
          className="space-y-3"
          noValidate
          onSubmit={async (e) => {
            e.preventDefault();
            const r = await submitDataIssue({ billNumber, message: text });
            setState(r.ok ? "sent" : r.reason === "invalid" ? "invalid" : "fallback");
          }}
        >
          <p className="text-slate-700">
            Something wrong on the {billNumber} page, such as a patron, a date or an outcome? Tell us what and, if you
            can, where the correct information is.
          </p>
          <div className="flex flex-col gap-1 text-sm">
            <label htmlFor="issue-text">What is wrong</label>
            <textarea
              id="issue-text"
              rows={4}
              className="rounded border border-slate-300 px-2 py-2 text-base"
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
          </div>
          <button type="submit" className="rounded bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700">
            Send report
          </button>
          <div role="status" className="text-sm text-slate-800">
            {state === "invalid" && "Please describe the problem in a few words."}
            {state === "sent" && "Thank you. We read every report."}
            {state === "fallback" && (
              <>
                Reports from this form open soon.{" "}
                <a
                  className="underline"
                  href={dataIssueMailto(contactEmail, billNumber, text, typeof window === "undefined" ? "" : window.location.href)}
                >
                  Send it by email instead
                </a>
                .
              </>
            )}
          </div>
        </form>
    </Modal>
  );
}
