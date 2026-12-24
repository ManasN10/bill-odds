"use client";
// "Report a data issue": a short form about this bill's page (D-15). While reports are switched
// off, submitting offers to send the report by email instead (the reader's own mail app).
import { useState } from "react";
import { ISSUE_CATEGORIES, type IssueCategory, dataIssueMailto, submitDataIssue } from "@/lib/submit";
import { Honeypot } from "../Honeypot";
import { Modal } from "../Modal";

export function ReportIssue({ billNumber, contactEmail }: { billNumber: string; contactEmail: string }) {
  const [text, setText] = useState("");
  const [category, setCategory] = useState<IssueCategory>("other");
  const [website, setWebsite] = useState("");
  const [state, setState] = useState<"idle" | "invalid" | "fallback" | "sent" | "limited">("idle");
  return (
    <Modal
      title="Report a data issue"
      trigger={<>Report a data issue</>}
      triggerClassName="text-sm text-slate-700 underline hover:text-slate-900"
    >
        <form
          className="relative space-y-3"
          noValidate
          onSubmit={async (e) => {
            e.preventDefault();
            const r = await submitDataIssue({ billNumber, message: text, category, pagePath: window.location.pathname, website });
            setState(r.ok ? "sent" : r.reason === "invalid" ? "invalid" : r.reason === "rate_limited" ? "limited" : "fallback");
          }}
        >
          <p className="text-slate-700">
            Something wrong on the {billNumber} page, such as a patron, a date or an outcome? Tell us what and, if you
            can, where the correct information is.
          </p>
          <div className="flex flex-col gap-1 text-sm">
            <label htmlFor="issue-category">What it is about</label>
            <select
              id="issue-category"
              className="rounded border border-slate-300 px-2 py-2 text-base"
              value={category}
              onChange={(e) => setCategory(e.target.value as IssueCategory)}
            >
              {Object.entries(ISSUE_CATEGORIES).map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </select>
          </div>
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
          <Honeypot value={website} onChange={setWebsite} />
          <button type="submit" className="rounded bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700">
            Send report
          </button>
          <div role="status" className="text-sm text-slate-800">
            {state === "invalid" && "Please describe the problem in a few words (up to 2,000 characters)."}
            {state === "limited" && "Too many reports from this connection. Please try again in an hour."}
            {state === "sent" && "Thank you. We read every report."}
            {state === "fallback" && (
              <>
                This form cannot send reports yet.{" "}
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
