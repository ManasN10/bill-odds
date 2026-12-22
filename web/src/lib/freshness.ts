// How old the forecasts are, and whether they count as stale (D-51, D-52, invariant 9).
//
// The site is static: each pipeline run builds and deploys it with that run's data. So the age
// has to be worked out in the reader's browser, from status.json's generated_at_utc and the
// reader's clock. If the pipeline stops, the last good forecasts stay up, and once they are older
// than status.json's stale_after_minutes every page says so.

export type Freshness = {
  ageMinutes: number;
  isStale: boolean;
  // "Updated 5 minutes ago", "Updated 3 hours ago", "Updated 2 days ago".
  label: string;
};

function plural(n: number, unit: string): string {
  return `${n} ${unit}${n === 1 ? "" : "s"}`;
}

// Plain-English age, rounded down: 59 minutes is "59 minutes", 61 is "1 hour".
export function ageText(minutes: number): string {
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${plural(minutes, "minute")} ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${plural(hours, "hour")} ago`;
  return `${plural(Math.floor(hours / 24), "day")} ago`;
}

export function freshness(
  generatedAtUtc: string,
  staleAfterMinutes: number,
  nowMs: number,
): Freshness {
  // A reader's clock can run slightly behind the server's; never show a negative age.
  const ageMinutes = Math.max(0, Math.floor((nowMs - Date.parse(generatedAtUtc)) / 60_000));
  return {
    ageMinutes,
    isStale: ageMinutes > staleAfterMinutes,
    label: `Updated ${ageText(ageMinutes)}`,
  };
}
