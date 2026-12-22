"use client";
// "Updated N minutes ago" and the stale notice (step 7 of the walking skeleton; invariant 9).
//
// The HTML is built when the pipeline deploys, so it cannot know how old it is when someone reads
// it. The server renders the absolute time; in the browser a clock that ticks once a minute
// replaces it with the age, and shows the notice once the data is older than the threshold.
import { useSyncExternalStore } from "react";
import { formatTimestamp } from "@/lib/format";
import { freshness } from "@/lib/freshness";

// A tiny clock store. React requires the snapshot to stay the same between changes, so the time
// is read once and refreshed by the ticker, not read fresh on every call. useSyncExternalStore
// gives the server (and the first, hydrating render) `null`, so the HTML and the first client
// render match; then the browser re-renders with the real time.
let clientNow = typeof window === "undefined" ? 0 : Date.now();
function subscribe(onChange: () => void): () => void {
  const tick = () => {
    clientNow = Date.now();
    onChange();
  };
  tick();
  const id = window.setInterval(tick, 30_000);
  return () => window.clearInterval(id);
}
const readNow = () => clientNow;
const serverNow = () => null;

function useNow(): number | null {
  return useSyncExternalStore(subscribe, readNow, serverNow);
}

type Props = { generatedAtUtc: string; staleAfterMinutes: number };

export function UpdatedAgo({ generatedAtUtc, staleAfterMinutes }: Props) {
  const now = useNow();
  const absolute = formatTimestamp(generatedAtUtc);
  if (now === null) return <>Updated {absolute}</>;
  const f = freshness(generatedAtUtc, staleAfterMinutes, now);
  return (
    <time dateTime={generatedAtUtc} title={absolute}>
      {f.label}
    </time>
  );
}

export function StaleNotice({ generatedAtUtc, staleAfterMinutes }: Props) {
  const now = useNow();
  if (now === null) return null;
  const f = freshness(generatedAtUtc, staleAfterMinutes, now);
  if (!f.isStale) return null;
  // Amber, with the word "Notice" and full sentences: the color is never the only signal.
  return (
    <div role="status" className="border-b border-amber-300 bg-amber-50 text-amber-950">
      <p className="mx-auto max-w-5xl px-4 py-2 text-sm">
        <strong>Notice:</strong> these forecasts may be out of date. They were last updated{" "}
        <span className="tabular-nums">{formatTimestamp(generatedAtUtc)}</span>, and the regular
        update has not run since. The last complete forecasts are shown.
      </p>
    </div>
  );
}
