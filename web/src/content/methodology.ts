// The methodology page's sentences that carry numbers, quoted from docs/MODEL_CARD.md and
// checked against it by modelCard.test.ts. The page's other prose has no numbers.

export const TRAINING_SENTENCE =
  "The model learned from the House and Senate bills of 2016-2025: 20,781 bills, followed day by day from filing to their end.";

export const STEPS_SENTENCE =
  "Each of the four steps has its own model, and each is the average of two kinds of model (on the log-odds scale): a logistic regression and LightGBM gradient-boosted trees.";

export const CLIP_SENTENCE = "Published chances are kept between 0.5% and 99.5%, so an open bill never shows 0% or 100%.";

export const TESTING_SENTENCE =
  "Each session from 2019 to 2025 was forecast by a model trained only on the sessions before it (a rolling-origin backtest), and the configuration was chosen on those seven sessions. Then 2026, which no step had read, was scored once, on 2026-12-22.";

export const EXPLAIN_SENTENCE =
  "Each bill page lists the groups of factors that raise and lower its forecast most, out of 12 groups, with the size of each push measured by Shapley values.";

export const INTERVAL_SENTENCE =
  "Every interval on the scorecard comes from 1,000 bootstrap resamples of whole bills, with identical House and Senate companions kept together.";

export const METHOD_FACTS = [
  TRAINING_SENTENCE,
  STEPS_SENTENCE,
  CLIP_SENTENCE,
  TESTING_SENTENCE,
  EXPLAIN_SENTENCE,
  INTERVAL_SENTENCE,
];
