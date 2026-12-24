// Text the scorecard and methodology pages quote from docs/MODEL_CARD.md. Every number here is
// copied from the model card, never worked out on the site; modelCard.test.ts fails if a number
// in this file does not appear in the model card, so a copy cannot drift from its source.

export const PRE_D57_NOTE =
  "The 2026 result belongs to the model as it was trained on 2026-12-22, before a fix to how training rows treat a bill that passed both chambers but whose enrollment LIS had not yet recorded (decision D-57). The fix changed 150 of 1,019,122 training rows and no final outcome. The backtest was rerun after the fix with the same configuration; the 2026 test was not rerun, because a one-time test is run once.";

// Model card §2.1, "What was seen of 2026 before the test" (owner, 2026-12-23: disclose it).
export const SEEN_2026 =
  "What was seen of 2026 before the test: aggregate 2026 outcomes (how many bills passed, were enacted and were vetoed) were seen in early data checks. No model, baseline or tuning step read 2026 before the test, and the governor-stage model was chosen on the 2019-2025 backtest sessions only. One exception is on record: two rules that decide which days a bill counts as open in the training data were prompted by 2026 cases (16 of 21 reopened 2026 bills were enacted). Neither rule reads an outcome or was tuned on one, and both were fixed before the test ran, but the test is not untouched by design.";

export const BACKTEST_OPTIMISM =
  "These scores are somewhat optimistic: the model's configuration was chosen on these same seven sessions, and the baselines were not tuned. The one-time 2026 test is the unbiased estimate.";

export type WeakSpot = { title: string; text: string };

export const WEAK_SPOTS: WeakSpot[] = [
  {
    title: "Early forecasts are only modestly better than a simple rule",
    text: "On the day a bill is filed, most bills look alike. In the backtest the model's Brier score at filing is 0.226 against 0.240 for the best simple baseline (always saying 50% scores 0.25), and its AUC is 0.65. The model is much stronger once committees have acted.",
  },
  {
    title: "A session with one party in control of everything",
    text: "2027 is a session under unified government, like 2020, 2021 and 2026. In 2020, the first such session in the training data, the model under-forecast majority-party bills by 18 points at launch and lost to the simplest political baseline at filing, at launch and on adjournment eve. 2021 did not repeat this, and 2026 showed no party gap over 5 points. Only two training sessions (2020-2021) resemble 2027, so the political effects rest on little data. This is disclosed, not modeled.",
  },
  {
    title: "Overconfident late in the session, in the 80-90% range",
    text: "In the 2026 test, bills forecast 80-90% on the eve of crossover (584 bills, 0.862 on average) became law at a rate of 0.777, and on the eve of adjournment (84 bills, 0.878) at 0.702. In the backtest, early forecasts in the 10-40% range ran 3-5 points too low. No calibration map is applied: none beat the raw forecasts in the backtest, and none was added after the test.",
  },
  {
    title: "Crossover eve was weaker in 2026 than in the backtest",
    text: "On the eve of crossover in 2026 the Brier score was 0.1136 against a backtest mean of 0.0948, and the AUC 0.868 against 0.928. The model still beat the baseline there, by a smaller margin.",
  },
  {
    title: "Two data sources",
    text: "2016-2022 come from LegiScan, 2023 onward from the Legislative Information System. The overlap check on 2023-2024 passed, but small differences in how each source records actions remain possible. Backtest sessions 2019-2022 are graded on LegiScan-sourced outcomes.",
  },
  {
    title: "Companion bills",
    text: "Identical House and Senate bills usually share a fate. They are matched on title, and every interval resamples them together, but a match on title can miss companions whose titles differ.",
  },
  {
    title: "What the model cannot know",
    text: "Private negotiations, a governor's last-minute decision, floor amendments and a member's change of mind are not in the data until they happen. Published odds may also change behavior, which no backtest can measure.",
  },
];

// Model card §8, "Reflexivity".
export const REFLEXIVITY =
  "Published odds can change behavior: an advocate may push harder for a bill shown at 30%, or give up on one shown at 5%. The backtest cannot measure this, because the forecasts were not public in those years.";

// Model card §4, "Calibration".
export const CALIBRATION =
  "Before choosing, two standard corrections (isotonic and Platt maps) were compared with leaving the probabilities as they are, for each stage and for the headline chance, each fitted only on earlier sessions. Neither did better anywhere, so none is applied. Some reliability bins remain off by more than chance explains; the scorecard lists them.";

// Model card §9, "Versioning".
export const VERSIONING = [
  "v1.0 is fitted on 2016-2026 with the configuration chosen on the 2019-2025 backtests, then frozen before day 1 of 2027. Its forecasts are published with their model version and kept in the immutable audit log.",
  "Any later change (a new feature, a new calibrator) ships as a new version, scored separately from v1.0.",
];
