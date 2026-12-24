// Placements the why-card experiment chooses between (D-14, D-64). The experiment assigns them
// in lib/experiment.ts; while it is off, the default below is what every visitor gets.
//
// drivers placement: where "Why the model thinks this" sits on a bill page.
//   card_below_forecast: an open card right under the forecast (the default).
//   collapsed_below: a collapsed section under the stage funnel.
export const DRIVERS_PLACEMENTS = ["card_below_forecast", "collapsed_below"] as const;
export type DriversPlacement = (typeof DRIVERS_PLACEMENTS)[number];
export const DEFAULT_DRIVERS_PLACEMENT: DriversPlacement = "card_below_forecast";
