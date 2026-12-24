// Server-side analytics: one event, follow_confirmed, sent to PostHog under the stored anonymous
// distinct id. Off (a no-op) without POSTHOG_KEY or without a distinct id.
import "server-only";
import type { EventMap, EventName } from "@/lib/analytics";

export interface ServerAnalytics {
  capture<E extends EventName>(event: E, distinctId: string | null, properties: EventMap[E]): Promise<void>;
}

export const noAnalytics: ServerAnalytics = { capture: async () => {} };

export function posthogServer(key: string, host: string, fetchImpl: typeof fetch = fetch): ServerAnalytics {
  return {
    async capture(event, distinctId, properties) {
      if (!distinctId) return;
      try {
        await fetchImpl(`${host}/i/v0/e/`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          // $ip null: PostHog must not record the server's (or anyone's) address.
          body: JSON.stringify({ api_key: key, event, distinct_id: distinctId, properties: { ...properties, $ip: null } }),
          signal: AbortSignal.timeout(3_000),
        });
      } catch {
        // Analytics never blocks or fails a confirmation.
      }
    },
  };
}
