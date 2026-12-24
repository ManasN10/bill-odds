// The columns of the forecasts CSV, in file order (model/publish.py DOWNLOAD_COLUMNS). The
// end-to-end test checks this list against the header of the file the site serves.
export const COLUMNS: [string, string][] = [
  ["bill_number", "HB or SB and the number, e.g. HB1234."],
  ["title", "The short title from the Legislative Information System."],
  ["chamber", "Chamber of origin: House or Senate."],
  ["chief_patron", "The chief patron's name; empty if unknown."],
  ["patron_party", "The chief patron's party as a letter (D, R, I); empty if unknown."],
  ["status", "open, enacted, failed (a sustained veto included), incorporated, continued, or awaiting_record (a deadline passed and the official record has not caught up)."],
  ["stage", "Highest step reached: 0 introduced, 1 cleared first committee, 2 passed its chamber, 3 passed both chambers in the same text, 4 became law."],
  ["stage_label", "The stage in words."],
  ["p_law", "Chance of becoming law, 0 to 1, six decimals; empty for a bill that is decided or awaiting its record."],
  ["tier", "likely (70% or more), toss_up (30-69%) or long_shot (under 30%); empty when p_law is empty."],
  ["p_law_change_24h", "Today's p_law minus yesterday's; empty when either is missing."],
  ["is_carryover", "true if the bill was continued from the previous session."],
  ["latest_action_date", "Date of the bill's latest recorded action (Eastern time)."],
  ["model_version", "The model that produced the forecast."],
  ["generated_at_utc", "When this file was made (UTC)."],
  ["lis_url", "The bill's page on the Legislative Information System."],
];
