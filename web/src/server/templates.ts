// The two emails: the sign-up confirmation and the daily digest. Plain, neutral and accessible
// (invariant 7): the same sentences for every bill, the state's action text in quotation marks,
// real text in the HTML (no images), and a plain-text part with the same words.
import "server-only";
import type { Digest } from "@/lib/contract";
import { formatChange, formatDate, formatPercent } from "@/lib/format";
import type { Email } from "./mailer";

type DigestItem = Digest["items"][number];

function esc(s: string): string {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function unsubscribeHeaders(unsubscribeUrl: string): Record<string, string> {
  // RFC 8058: a mail client may POST "List-Unsubscribe=One-Click" to this URL to unsubscribe.
  return { "List-Unsubscribe": `<${unsubscribeUrl}>`, "List-Unsubscribe-Post": "List-Unsubscribe=One-Click" };
}

function page(title: string, paragraphs: string[], unsubscribeUrl: string): string {
  const body = paragraphs.map((p) => `<p style="margin:0 0 16px">${p}</p>`).join("");
  return (
    `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>${esc(title)}</title></head>` +
    `<body style="font-family:system-ui,sans-serif;font-size:16px;line-height:1.5;color:#0f172a;max-width:600px;margin:0 auto;padding:16px">` +
    `${body}<p style="margin:24px 0 0;font-size:14px;color:#334155">You get this email because you followed bills on Bill Odds. ` +
    `<a href="${esc(unsubscribeUrl)}" style="color:#0f172a">Unsubscribe</a>.</p></body></html>`
  );
}

export function confirmationEmail(to: string, a: { confirmUrl: string; unsubscribeUrl: string; bills: string[] }): Email {
  const list = a.bills.join(", ");
  const lines = [
    `Please confirm that you want an email when ${list} ${a.bills.length === 1 ? "moves" : "move"}: a committee or floor vote, the governor's action, a hearing the next day, or a change of 15 points or more in the chance of becoming law.`,
    "Confirm here (the link works for 48 hours):",
    a.confirmUrl,
    "If you did not ask for this, ignore this email and nothing more will be sent.",
  ];
  return {
    to,
    subject: "Confirm your Bill Odds alerts",
    text: `${lines.join("\n\n")}\n\nUnsubscribe: ${a.unsubscribeUrl}\n`,
    html: page(
      "Confirm your Bill Odds alerts",
      [esc(lines[0]), `<a href="${esc(a.confirmUrl)}" style="color:#0f172a;font-weight:600">Confirm my alerts</a> (the link works for 48 hours).`, esc(lines[3])],
      a.unsubscribeUrl,
    ),
    headers: unsubscribeHeaders(a.unsubscribeUrl),
  };
}

// The sentences for one bill. The order is fixed: what was recorded, the chance, the hearing.
export function itemLines(item: DigestItem): string[] {
  const out: string[] = [];
  if (item.event) out.push(`Recorded on ${formatDate(item.event.date)}: \u201c${item.event.text}\u201d.`);
  if (item.p_law !== null) {
    const move = item.change_24h !== null && item.reasons.includes("moved") ? ` (${formatChange(item.change_24h)} since the day before)` : "";
    out.push(`Chance of becoming law: ${formatPercent(item.p_law)}${move}. Stage: ${item.stage_label}.`);
  } else {
    out.push(`Stage: ${item.stage_label}.`);
  }
  if (item.hearing) {
    out.push(`On the docket on ${formatDate(item.hearing.date)}: ${item.hearing.committee.name} (${item.hearing.committee.chamber}).`);
  }
  return out;
}

export function digestEmail(
  to: string,
  a: { siteUrl: string; digestDate: string; items: DigestItem[]; unsubscribeUrl: string },
): Email {
  const n = a.items.length;
  const subject = `Bill Odds: ${n} ${n === 1 ? "bill" : "bills"} you follow, ${formatDate(a.digestDate)}`;
  const text: string[] = [];
  const html: string[] = [];
  for (const item of a.items) {
    const url = `${a.siteUrl}/bill/${item.bill_number}`;
    const lines = itemLines(item);
    text.push(`${item.bill_number}: ${item.title_short}\n${lines.join("\n")}\n${url}`);
    html.push(
      `<strong><a href="${esc(url)}" style="color:#0f172a">${esc(item.bill_number)}</a>: ${esc(item.title_short)}</strong><br>` +
        lines.map(esc).join("<br>"),
    );
  }
  const note = "Chances are the model's estimates from past sessions. Data: Virginia Legislative Information System.";
  return {
    to,
    subject,
    text: `${text.join("\n\n")}\n\n${note}\n\nUnsubscribe: ${a.unsubscribeUrl}\n`,
    html: page(subject, [...html, esc(note)], a.unsubscribeUrl),
    headers: unsubscribeHeaders(a.unsubscribeUrl),
  };
}
