// The one place analytics events are named (web rules; D-14). Every event and its properties are
// typed here, and no property can hold an email address, form text or an IP address.
export type Variant = "control" | "test";

export type EventMap = {
  // Sent by the server when an address confirms, under the visitor's anonymous id (never the email).
  follow_confirmed: { variant: Variant | null; n_follows: number };
};

export type EventName = keyof EventMap;
