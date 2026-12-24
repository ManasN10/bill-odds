// Structured server logs. Fields are typed as short scalars and checked here, so an email
// address or a token can never be logged by accident: anything that looks like one is refused.
import "server-only";

export type LogFields = Record<string, string | number | boolean | null>;

const EMAILISH = /[^\s@]+@[^\s@]+/;
const TOKENISH = /[A-Za-z0-9_-]{32,}/;

export function logEvent(event: string, fields: LogFields = {}, sink: (line: string) => void = console.log): void {
  for (const [k, v] of Object.entries(fields)) {
    if (typeof v === "string" && (EMAILISH.test(v) || TOKENISH.test(v))) {
      throw new Error(`log field ${k} looks like an email address or a token`);
    }
  }
  sink(JSON.stringify({ event, ...fields }));
}
