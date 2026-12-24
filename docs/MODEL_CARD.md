# Model card: Bill Odds forecasts

**Status:** in development. v1.0 is frozen before the 2027 session opens (Jan 13, 2027). The configuration was chosen on the 2019-2025 backtests (§5), with no 2026 outcome. The one-time test on 2026 (D-06) ran once, on 2026-12-22, after that choice was committed. Its result is in §6. Nothing was retuned after it.

**The 2026 result belongs to the configuration before the D-57 fix.** On 2026-12-22, after the test, the outcome label and the training rows were changed so that a bill that passed both chambers is not counted dead at adjournment while LIS has yet to record its enrollment (D-57). That changed 150 of 1,019,122 training rows (2016-2025) and no final outcome. The backtest (§5) was rerun with the same `model/selected_config.json`, with nothing selected or tuned. The 2026 test was not rerun: its rows and labels are unchanged (same keys and labels at all four checkpoints), but its models were trained on the rows from before the fix.

## 0. Intended use
- **What it is for.** An estimated probability that each House and Senate bill of the 2027 Virginia regular session becomes law, updated as the bill moves, with the main factors explained. Readers: advocates, reporters, legislative staff, students and residents who want to know which bills are likely to move.
- **Out of scope.** It is not a statement about whether a bill *should* pass, and the same method applies to every bill (invariant 7). It does not forecast resolutions, budget bills or special sessions (invariant 3). It does not forecast the content of the final law (amendments, substitutes), only whether this bill number gets a chapter. It is not a tool for individual decisions with legal or financial stakes.

## 1. The problem, defined exactly

### 1.1 What is forecast
For every House Bill and Senate Bill in a regular session (scope: invariant 3, D-02), on every day it is still open, the probability that **this bill number becomes law**: it receives a chapter in the Acts of Assembly (`enacted`, D-01). A bill incorporated into another bill counts as not enacted; the secondary target `policy_enacted` credits it when its survivor is enacted.

A forecast for day `t` uses only what was known by the end of day `t` (invariant 1, D-46, D-50). The features are the columns of `feat_bill_day`, one row per open bill per day, each registered with its as-of rule in `model/feature_registry.yaml`.

### 1.2 Milestones
A bill's progress is an ordinal stage, the highest milestone reached so far (`current_stage`):

| Stage | Milestone | Reached when |
|---|---|---|
| M0 | introduced | the bill is filed or prefiled |
| M1 | cleared its first committee | a committee in the chamber of origin reports it |
| M2 | passed its chamber of origin | the chamber of origin passes it |
| M3 | passed both chambers | it is enrolled (both chambers agreed on one text) |
| M4 | enacted | it receives a chapter number |

"Reaching `M_j`" means the highest milestone reached is at least `j`, so the events are **nested by construction**: a bill that reached M3 has reached M2 and M1. The data agree with that ordering:
- in the warehouse (2016-2027) no bill has a milestone without the one before it;
- `enacted = 1` holds exactly when the highest milestone is M4;
- no forecast row's `current_stage` exceeds the bill's final milestone.

A forecast row never has stage M4, because forecasting stops the day before a bill is resolved (D-46).

### 1.3 The headline formula
For a bill at stage `k` on date `t`, with information `X_t`:

```
P(enacted | X_t) = Π_{j = k+1 .. 4} P_j(X_t),    where   P_j(X_t) = P(reach M_j | reach M_{j-1}, X_t)
```

**Why this is exact.** Write `R_j` for the event "the bill's highest milestone is eventually at least `M_j`". By that definition, `R_4 ⊂ R_3 ⊂ R_2 ⊂ R_1 ⊂ R_0`. The chain rule of probability then gives

```
P(R_4 | X_t) = P(R_4 | R_3, X_t) · P(R_3 | R_2, X_t) · … · P(R_{k+1} | R_k, X_t) · P(R_k | X_t)
```

A bill at stage `k` on date `t` has already reached `M_k`, so `P(R_k | X_t) = 1`, which leaves the product above. No independence assumption is involved: every factor conditions on the same information `X_t`. The formula holds exactly as long as each factor `P_j` is estimated on the right rows.

### 1.4 The right rows for each stage model
Stage model `j` (for `j` = 1 to 4) estimates `P_j(X_t)`. To do that for a bill seen at any stage below `j`, it trains on:
- **rows:** every snapshot row `(bill, t)` whose stage on `t` is below `j` and whose bill eventually reached `M_{j-1}`;
- **label:** whether the bill went on to reach `M_j`;
- **features:** the row's features as of `t`, with `current_stage` among them.

A row at stage `k < j-1` belongs in model `j` because the live forecast for such a bill needs `P_j` evaluated on today's information. The training rows have to match that: information as of `t`, conditional on the bill reaching `M_{j-1}` later.

**Why not train model `j` only on rows already at stage `j-1`?** Those rows hold information that does not exist yet for a bill further back. For example, a committee vote margin exists for a bill already reported, but not for a bill still in committee. A model trained only on later rows would meet such inputs missing for the first time when forecasting live: training/serving skew. Training on every earlier stage, with `current_stage` as a feature, lets each model learn what it can and cannot know at each point in a bill's life.

Measured on the training sessions 2016-2025 (2026, the test session, is not included), the four stage models have these training sets:

| Model | Question | Rows | Bills | Bills that reached `M_j` |
|---|---|---:|---:|---:|
| P1 | clears first committee | 448,016 | 20,781 | 11,813 |
| P2 | passes chamber of origin, given M1 | 292,167 | 11,818 | 10,663 |
| P3 | passes both chambers, given M2 | 526,926 | 10,664 | 8,930 |
| P4 | enacted, given M3 | 669,612 | 8,930 | 8,350 |

### 1.5 What the model is called
For an ordinal outcome ("highest stage reached"), a chain of conditional models like this is a **continuation-ratio** (or sequential) model: each stage model gives the probability of continuing past a stage, given that the bill got there. Because the features change from day to day, it is also a **discrete-time multi-state model**, in which the bill moves through states M0 → M1 → M2 → M3 → M4 and can leave at any state by dying.

### 1.6 Row weights (D-54)
Every bill-day row gets equal weight, multiplied by its session's recency weight. No weight depends on a bill's future.
- **Recency.** Each training session's rows are multiplied by an exponential recency weight `0.5^((S - 1 - s) / h)`. Here `S` is the session predicted, `s` the training session (so the latest training session gets weight 1), and `h` the half-life in sessions. The half-life is chosen from {1, 2, 4, 8, ∞} by mean backtest log loss (D-07); ∞ weights all sessions equally.
- **After resolution.** Rows after a bill is resolved do not exist: the forecast rows stop the day before resolution (D-46).
- **Why equal weights.** Live scoring weighs every open bill-day the same, so training does too. A weight such as 1 ÷ (the bill's rows at its stage), which an earlier plan used so that long stays would not dominate, depends on when the bill will leave the stage. That is future information. Weighted fitting estimates E[wY | X] / E[w | X] rather than P(Y | X) whenever the weight is related to the outcome given X_t, and it is: bills that stall die. A test checks that a row's weight does not change when the bill's later rows are removed.
- **Bills, not rows.** A bill's days are not independent observations: a bill open for 60 days is one outcome, not 60. Every bootstrap interval resamples whole bills (in companion clusters), never rows, and every result gives the number of bills next to the number of rows.

## 2. Validation design and baselines

### 2.1 Rolling-origin backtest (D-06, `config/splits.yaml`, `model/splits.py`)
For each fold year `S` from 2019 to 2025, every model is fit on the sessions before `S` and scored on `S`. The folds choose the model, its hyperparameters, the recency half-life and the calibrator. Preprocessing (scalers, encoders) is fit inside each fold's training sessions only.
- **Data sources by session (D-05, D-28).** 2016-2022 come from LegiScan (CC BY 4.0); 2023 onward from the Virginia Legislative Information System (LIS). Only the LIS copy of 2023-2024 is used for training and scoring; the LegiScan copy of those years served only the overlap check (`reports/overlap_2023_2024.md`). **Folds 2019-2022 are scored on LegiScan-sourced labels**, and every fold result says so.
- **The one-time test.** The 2026 session was scored once, on 2026-12-22, with the configuration committed before the run, and the result is logged in D-06 (§6). No fold, tuning step or baseline read it before then. `model/splits.py` now refuses it for good, because `test_run_logged` is true.
  - **What was seen of 2026 before the test.** Aggregate 2026 outcomes (bills passed, enacted and vetoed) were seen in the early data checks and are quoted in D-08 and `docs/RECON.md`. No model, baseline or tuning step read 2026 before the test, and the governor-stage model (D-08) was chosen on the 2019-2025 folds only. One exception is on record (D-49): two rules that decide which days a bill is open in the training rows (how long a bill stays open after it is left in committee, and when a reopened bill counts as open again) were prompted by 2026 cases, 16 of 21 reopened 2026 bills having been enacted. Neither rule reads an outcome label or was tuned on one, and both were fixed before the test ran, but the test is not untouched by design.
- **Checkpoints (D-10, D-54).** Each fold is scored at four checkpoints, each counting only bills still open then:
  - `at_filing`: each bill's first forecast;
  - `launch`: day 0, the day before the session opens;
  - `crossover_eve`: the forecast published on the morning of crossover day, from data through the day before;
  - `adjournment_eve`: the morning of the last scheduled day, from data through the day before.

  The dates come from the calendar features, so they are the scheduled dates as known on the day, never the realized ones (D-43). 2021's end was revised on Feb 4 to Feb 27, so its eve is Feb 26.

### 2.2 Baselines (`model/baselines.py`)
Three simple models that every real model must beat. Each is fit per fold, on that fold's training sessions only, as a rate per cell with additive smoothing. At each checkpoint, B2 and B3 count the training bills open at that same checkpoint, which is the population being scored:
- **B1:** the overall share of bills enacted in earlier sessions.
- **B2:** `P(enacted | current_stage, is_short_session)`.
- **B3:** `P(enacted | current_stage, patron_is_majority, patron_matches_governor_party, unified_government)`.

The counting unit and smoothing are explained in `model/baselines.py` and D-54. Their backtest scores are in `reports/backtest/baselines.md`. Mean Brier score over the seven folds:

| Checkpoint | B1 | B2 | B3 |
|---|---:|---:|---:|
| at filing | 0.2464 | 0.2464 | 0.2404 |
| launch | 0.2485 | 0.2479 | 0.2430 |
| crossover eve | 0.2674 | 0.1351 | 0.1324 |
| adjournment eve | 0.3419 | 0.0916 | 0.0875 |

Folds 2019-2022 are scored on LegiScan-sourced labels. B3 is the reference for the published Brier skill score (D-10).

## 3. Data and design
- **Sources by session (D-05, D-28).** 2016-2022: LegiScan datasets (CC BY 4.0, https://legiscan.com), used as training history. 2023 onward: the Virginia Legislative Information System data files (https://lis.virginia.gov/data-files). Only derived data is published; the raw files are never committed (invariant 6). The LegiScan copy of 2023-2024 was used once, for the overlap check, and never for training.
- **Overlap check** (`reports/overlap_2023_2024.md`, D-28): 2023-2024 were built from both sources through the same SQL. Result: pass. The in-scope bill sets match exactly; `enacted` agrees on 100% (2023) and 99.96% (2024, one bill whose final row is missing from LegiScan).
- **Rows.** One row per open bill per day (`feat_bill_day`), from filing to the day before the bill is resolved (D-46). Features use only information dated on or before the row's day (invariant 1); each is registered with its as-of rule in `model/feature_registry.yaml`.
- **Features excluded (D-29).** A feature must be computable the same way in every training session (LegiScan, legacy LIS and the new LIS files). Excluded for that reason, among others: hearing schedules, fiscal impact statements, legislator seniority, committee roles and chairs, `is_by_request`, co-patron counts, Code sections, subject tags, companion bills and similar prior bills. Each has its reason in the registry.

## 4. Models and calibration
Chosen on the 2019-2025 backtest folds only, by mean out-of-fold stage log loss (`model/train.py`, `reports/backtest/model_selection.md`, `model/selected_config.json`, D-55). Row weights: equal per bill-day times the recency weight (D-54).

| stage | model | logistic (C, half-life) | LightGBM (leaves, rate, min rows per leaf, feature fraction; half-life) | mean stage log loss: logistic / LightGBM / blend |
|---|---|---|---|---|
| P1 committee | blend | 0.1, 1 session, with congestion | 15, 0.1, 3000, 0.4; 1 session | 0.5325 / 0.5286 / **0.5238** |
| P2 chamber | blend | 0.01, 4 sessions, with congestion | 15, 0.03, 1000, 0.6; 4 sessions | 0.2901 / 0.2935 / **0.2882** |
| P3 other chamber | blend | 0.001, none | 15, 0.1, 3000, 0.6; none | 0.4067 / 0.3930 / **0.3929** |
| P4 governor | blend | 0.001, none | 7, 0.1, 3000, 0.6; none | 0.1814 / 0.1831 / **0.1767** |

- **Logistic regression:** L2, standardized features, one-hot categories, three regime interactions. C in {0.0001, ..., 1}; the grid was widened while its smallest value kept winning.
- **LightGBM:** deterministic, 8 threads. Per stage: 30 configurations drawn with a fixed seed, the best one under each half-life, one with congestion, and up to 4 one step past the grid's edges (at most 40 in all; P1 used all 40). Trees are chosen by early stopping on the last training session, never on the fold's own session. Contributions are LightGBM's built-in TreeSHAP (`pred_contrib`). No monotone constraints. No direction was certain for P1-P3 across regimes. The tree search ran while P4 was still logistic, so a constraint on the LightGBM half of the P4 blend (for example, increasing in sharing the governor's party) was not tried; it is open for a later version. The chosen trees still sit on an edge of the widened grid (P1: feature fraction 0.4; P4: 7 leaves); the 40-configuration limit stays, so the grid was not widened again.
- **Blend:** the average of the two models' log-odds. Every stage uses the same rule: the blend is chosen when it beats both models on mean 2019-2025 stage log loss, and it does at every stage.
- **Governor stage (D-08 as amended).** D-08 first kept P4 logistic unless LightGBM alone won, and it does not (0.1831 vs 0.1814). The owner amended D-08 after seeing the backtest and before the 2026 test, so P4 follows the rule of P1-P3. The blend is 0.0047 better than logistic on average and better than logistic in 4 of 7 folds, including both unified-government folds; it beats both models in 3 (2021, 2023, 2025). In 2020 LightGBM alone was best (logistic 0.114, LightGBM 0.075, blend 0.085); in 2021 the blend was (0.0093, 0.0087, 0.0069). Because the rule was changed after the backtest results were seen, this choice adds to the selection optimism (§8).
- **Recency half-life:** chosen per stage from {1, 2, 4, 8, none}. Early stages prefer recent sessions; late stages weigh all sessions equally.
- **Committee congestion** (backlog ÷ max(1, days to the applicable deadline)) is a `derived` feature in `model/feature_registry.yaml`: a function of active features of the same row, computed by `model/matrix.py` for history and live alike. It is optional, and an optional feature is kept only when it lowers mean stage log loss by at least 0.0005:
  - kept for the logistic P1 (0.5369 → 0.5325) and P2 (0.2920 → 0.2901);
  - dropped for the logistic P4 (0.18139 → 0.18138, under the minimum) and P3 (0.4067 → 0.4077);
  - dropped for every LightGBM model (P1 0.5286 → 0.5358, P2 0.2935 → 0.2940, P3 0.3930 → 0.3962, P4 0.1831 → 0.1936; each configuration with congestion was built from a best configuration found earlier in the search).
- **Calibration:** isotonic and Platt maps were compared with no map, per stage and on the headline, each fold's map fitted on earlier folds only. No map won anywhere, so none is applied (`reports/backtest/summary.md`, "Calibration choices"). No other calibrator will be tried for v1.0; the bins that remain off are a known limitation (§5, §6, §8). Published probabilities are clipped to [0.5%, 99.5%].
- **Odds ratios** of the logistic models, with 95% intervals from 200 bootstrap resamples of companion clusters: `reports/odds_ratios.md`.

## 5. Results on the backtest
Mean over the seven folds (2019-2025), counting bills still open at each checkpoint, on the primary target `enacted`. These are the scores after the D-57 fix (rerun on 2026-12-22, same configuration); each moved by 0.0001 or less in Brier score and 0.0005 or less in log loss, and the scored rows are the same. 95% intervals come from 1,000 bootstrap resamples of companion clusters of whole bills (D-42). Full tables, per fold and per stage: `reports/backtest/summary.md` and `reports/backtest/{fold}/metrics.json`.

**These scores are somewhat optimistic.** The configuration was chosen on the same folds, and the baselines were not tuned. The one-time 2026 test (§6) is the unbiased estimate.

| checkpoint | bills (clusters) | Brier: staged | B1 | B2 | B3 | Brier skill vs B3 | log loss: staged / B3 | AUC: staged / B3 |
|---|---:|---|---:|---:|---:|---|---|---|
| at filing | 14,120 (11,815) | 0.2258 [0.2234, 0.2284] | 0.2464 | 0.2464 | 0.2404 | 0.061 [0.051, 0.070] | 0.642 / 0.674 | 0.649 / 0.568 |
| launch | 9,383 (8,194) | 0.2262 [0.2229, 0.2293] | 0.2485 | 0.2479 | 0.2430 | 0.069 [0.058, 0.080] | 0.643 / 0.680 | 0.651 / 0.558 |
| crossover eve | 11,250 (9,601) | 0.0948 [0.0906, 0.0990] | 0.2674 | 0.1351 | 0.1324 | 0.264 [0.244, 0.284] | 0.306 / 0.397 | 0.928 / 0.856 |
| adjournment eve | 6,062 (4,895) | 0.0521 [0.0478, 0.0567] | 0.3419 | 0.0916 | 0.0875 | 0.225 [0.174, 0.271] | 0.182 / 0.294 | 0.895 / 0.777 |

- **What this says.** On average over the seven folds, the staged model beats the best baseline (B3) at every checkpoint, on paired resamples.
  - **Not in every fold.** In fold 2020, the first unified-government session, it lost to B3 at filing (Brier 0.2560 vs 0.2535), at launch (0.2554 vs 0.2517) and on adjournment eve (0.0475 vs 0.0290); it won at crossover eve. 2021, the other unified-government fold, did not repeat this: the staged model won at all four checkpoints. It also lost narrowly in fold 2022 on adjournment eve (0.0610 vs 0.0597). It won every other fold and checkpoint.
  - Early in a bill's life the gain is modest. At filing, its Brier score is 0.226 against B3's 0.240 (a coin flip scores 0.25), and its AUC is 0.65. Most bills look alike on the day they are filed.
  - The model is much stronger once committees have acted.
- **Calibration.** Expected calibration error is 0.039-0.054 across the checkpoints, but some bins are off by more than their 95% Wilson intervals allow. This is a known limitation: no calibrator is applied, and no other will be tried for v1.0. The early-checkpoint bins that are off (pooled over folds; `reports/backtest/summary.md` lists every checkpoint):
  - **At filing:** 20-30% forecasts (2,294 bills; mean forecast 25.3%, observed 29.1%), 30-40% (3,096; 35.2%, 38.4%) and 50-60% (2,584; 54.6%, 50.6%), plus 6 bills at 80-90%.
  - **At launch:** 10-20% (706; 15.6%, 18.8%), 20-30% (1,663; 25.3%, 30.7%) and 30-40% (2,025; 35.1%, 39.1%). Early forecasts in the 10-40% range are 3-5 points too low.
  - **At crossover eve:** 0-10% (3,348; 1.2%, 0.0%), 10-20% (270; 15.3%, 7.0%), 20-30% (255; 25.0%, 16.1%), 60-70% (429; 65.3%, 56.9%), 70-80% (856; 75.8%, 72.7%) and 90-100% (2,466; 93.0%, 92.0%). Here the low and middle ranges are too high. Before the D-57 fix the 80-90% bin was flagged in place of 70-80% and 90-100%.
  - Reliability diagrams: `reports/backtest/reliability_*.svg`.
- **Staged vs flat.** A direct logistic model of P(enacted) on the same features does worse at every checkpoint (Brier 0.237 at filing, 0.069 at adjournment eve).
- **Secondary targets.** `policy_enacted` and "excluding incorporated bills" give the same picture.
- **Labels by source.** Folds 2019-2022 are graded on LegiScan-sourced labels, 2023-2025 on LIS labels.
  - A sensitivity check (not used for selection) trained on LIS sessions only, for folds 2024 and 2025.
  - It is clearly worse late in the session: adjournment-eve Brier 0.174 vs 0.073 in 2024, and 0.119 vs 0.080 in 2025.
  - Early in 2025 it is about the same. So the LegiScan years help.

### 5.1 Subgroups
Calibration-in-the-large is the mean forecast minus the observed rate. It is computed by chamber, patron party, majority status, prefiling and carryover. Gaps over 5 points are flagged, pooled over folds and fold by fold, in `reports/backtest/summary.md`.
- **Patron party and majority status.**
  - **Pooled:** at launch, Democratic patrons' bills were forecast 4.7 points too low.
  - **2020, the first session under unified government.** The model was trained on divided-government years. At launch it under-forecast majority-party (Democratic) bills by 18 points, and B3 by 12.
  - **2021:** the model was 9 points low and B3 21 points low.
  - **Other folds:** the gap changes sign from fold to fold (+8 in 2022, -5 in 2024, +4 in 2025).
  - 2027 is also a unified-government session, so this is the main known risk.
- **Carryovers:** only two carried-over bills were open at a checkpoint (2019 SB208 and SB944). Every other carryover in 2017-2025 died at the fall deadline before day 1 (D-24), so there is no meaningful carryover result.

## 6. The one-time 2026 test
The 2026 session was scored once, on 2026-12-22 (D-06), with the configuration committed before the run (commit `ba19d8d`). This result belongs to that configuration as it was trained then, before the D-57 fix to the training rows (see the status note at the top); it was not rerun after the fix. The models were trained on 2016-2025 and scored on every bill open in 2026 at each checkpoint, on the primary target `enacted`. The rule for judging the result was written in D-06 before the command was built. Under it, the model **beats B3** at a checkpoint when the paired 95% intervals (1,000 companion-cluster resamples) of both differences, in Brier score and in log loss, are below 0. **Nothing was retuned after the test:** v1.0 uses the same configuration. Full tables: `reports/test_2026/summary.md`; reliability diagrams: `reports/test_2026/reliability_*.svg`.

2026, like 2020, was a session under unified government (one party held the governorship and both chambers).

| checkpoint | bills (clusters) | Brier: staged / B3 | staged − B3 Brier | log loss: staged / B3 | staged − B3 log loss | AUC: staged / B3 | ECE: staged | result |
|---|---:|---|---|---|---|---|---|---|
| at filing | 2,362 (1,951) | 0.2167 / 0.2342 | -0.0175 [-0.0220, -0.0135] | 0.6213 / 0.6610 | -0.0397 [-0.0497, -0.0304] | 0.701 / 0.621 | 0.033 [0.024, 0.057] | beats B3 |
| launch | 1,533 (1,311) | 0.2178 / 0.2333 | -0.0156 [-0.0205, -0.0106] | 0.6239 / 0.6592 | -0.0353 [-0.0464, -0.0238] | 0.692 / 0.616 | 0.037 [0.024, 0.064] | beats B3 |
| crossover eve | 1,807 (1,504) | 0.1136 / 0.1315 | -0.0179 [-0.0243, -0.0119] | 0.3632 / 0.4089 | -0.0457 [-0.0632, -0.0278] | 0.868 / 0.834 | 0.047 [0.034, 0.064] | beats B3 |
| adjournment eve | 1,170 (893) | 0.0415 / 0.0467 | -0.0052 [-0.0066, -0.0037] | 0.1594 / 0.1973 | -0.0379 [-0.0513, -0.0259] | 0.845 / 0.697 | 0.017 [0.009, 0.032] | beats B3 |

- **What this says.** The staged model beats B3 at all four checkpoints, on both scores.
- **Compared with the backtest.**
  - At filing, at launch and on adjournment eve, its Brier score is better than its backtest mean: 0.2167 vs 0.2258, 0.2178 vs 0.2262, and 0.0415 vs 0.0521 (backtest after the D-57 fix; before it, 0.2259, 0.2263 and 0.0522).
  - **Crossover eve is worse than the backtest:** Brier 0.1136 against a backtest mean of 0.0948, and AUC 0.868 against 0.928. B3 scored about the same as in the backtest (0.1315 vs 0.1324), so the model's margin over B3 at crossover eve was much smaller in 2026. Its Brier skill vs B3 is 0.136 [0.091, 0.183], against 0.264 in the backtest.
- **Calibration: where it is off.** Late in the session the model is **overconfident in the 80-90% bin**:
  - at crossover eve, 584 bills were forecast 0.862 on average, and 0.777 were enacted;
  - on adjournment eve, 84 bills were forecast 0.878, and 0.702 were enacted.

  Bins whose mean forecast is outside the 95% Wilson interval:
  - at crossover eve, also 90-100% (559 bills: 0.926 forecast, 0.894 observed) and 50-60% (18 bills: 0.567, 0.833);
  - on adjournment eve, also 70-80% (4 bills: 0.773, 0.250);
  - at filing, 30-40% (244 bills: 0.357, 0.275) and 40-50% (348 bills: 0.448, 0.394);
  - at launch, 50-60% (464 bills: 0.559, 0.623).

  No calibrator is applied, and none was added after the test.
- **By party (calibration-in-the-large: mean forecast minus observed rate).** Patron party and majority status split the bills the same way in 2026: Democratic patrons were the majority. No gap of the staged model exceeds 5 points; B3's do at three places.

| checkpoint | Democratic (majority) patrons: bills, observed, gap staged / B3 | Republican (minority) patrons: bills, observed, gap staged / B3 |
|---|---|---|
| at filing | 1,645, 0.562, +0.002 / -0.009 | 717, 0.278, +0.015 / +0.080 |
| launch | 1,145, 0.594, -0.035 / -0.031 | 388, 0.286, -0.003 / +0.055 |
| crossover eve | 1,331, 0.687, +0.041 / +0.048 | 476, 0.418, +0.037 / +0.001 |
| adjournment eve | 967, 0.946, +0.021 / -0.002 | 203, 0.980, -0.003 / -0.055 |

- **Secondary targets.** `policy_enacted` and "excluding incorporated bills" give the same picture: the staged model's Brier score is below B3's at every checkpoint (`reports/test_2026/summary.md`).

## 7. Explanations
- **Per bill** (`model/explain.py`, `model/explanations.yaml`).
  - **Pushes.** Each feature's push on a stage forecast is its exact Shapley value, in log-odds: TreeSHAP for LightGBM, coefficient × (x - mean) for logistic regression.
  - **Effect on the headline.** A factor group's effect is the forecast minus the forecast with that group's push removed from every remaining stage. It is measured before the published clip, so a bill at 99.5% still shows its factors.
  - **What the page shows.** The top three groups raising and the top three lowering the forecast, if they move it by 0.05 points or more. Correlated features count as one group, in 12 groups. The committee's record (which committee, and its past kill and no-vote rates) is one group; its current workload (open bills, and bills per day left before the deadline) is another, so a push from a crowded committee is not explained by the committee's kill rate.
  - **Sentences.** Each sentence states the bill's own values (for example, whether it is in a money committee), never a claim inferred from the direction of the effect.
  - **Dated.** A sentence that depends on the day names the day its features are true for, the row's snapshot date: "As of Dec 15, it is not in a committee", "Recorded action on it in the 7 days to Dec 15: none". A forecast is read after that day (before the session, a bill's latest weekly row can be six days old), so "yet" or "at the moment" would be wrong. Facts fixed for the session (the chamber, the patron's party position, earlier sessions' records) carry no date. Each group in `model/explanations.yaml` is marked `dated`, and a test checks every sentence against it.
- **The effects do not add up to the forecast.** The stages multiply, so removing two groups together is not the sum of removing each. The page says so.
- **Global importance** (`reports/backtest/importance.md`, mean |log-odds push| on the 2025 fold):
  - P1: the subcommittee's recommendation and the patron's political position.
  - P2: the committee and the stage reached.
  - P3: recorded activity and votes.
  - P4: the patron's position relative to the governor, and the vote record.
  - The committee's workload matters most for P2 (0.48, next to the committee's record at 0.53).
- **Review.** 20 random bills of the 2025 backtest, one checkpoint day each, were read for neutrality and accuracy. 2027 explanations were held back until the 2026 test was logged, because some 2027 inputs (prior-session rates) are built from 2026 outcomes. The test is now logged; that review has not been done yet. The 2025 review found and fixed these wording faults:
  - grammar and plurals;
  - a vague fallback for "no subcommittee action";
  - a committee sentence that contradicted its direction;
  - a money-committee sentence inferred from the direction of the effect;
  - a large push from committee workload explained by the committee's kill rate (2025 SB1296: now "As of Feb 3, its committee has 123 bills open, including this one, with 1 day left before crossover", -39.5 points).
- **Known oddities left as they are.**
  - **Patron sentence.** Through the regime interactions, the same patron sentence ("belongs to the majority party ... does not share the governor's party") can raise one bill's forecast and lower another's. It is factual, and it is kept.
  - **Missing votes.** "As of Dec 15, it had no recorded vote" can appear as a factor raising the forecast, because the models compare a bill with no vote against the average bill.

## 8. Limitations
- **What the model cannot know.** Private negotiations, a governor's last-minute decision, floor amendments, and a member's change of mind are not in the data until they happen.
- **Reflexivity.** Published odds can change behavior: an advocate may push harder for a bill shown at 30%, or give up on one shown at 5%. The backtest cannot measure this, because the forecasts were not public in those years.
- **Few sessions.** Ten training sessions, and only two (2020-2021) under unified government like 2027. Regime effects rest on little data, so their intervals are wide.
- **Two data sources.** 2016-2022 come from LegiScan. The overlap check passed, but small differences in how each source records actions remain possible; fold results say which source graded them.
- **Regime change.** In 2020, the first session under unified government, majority-party bills were under-forecast by 16-18 points (§5.1), and the staged model lost to B3 at filing, at launch and on adjournment eve (§5). 2021 did not repeat this. Only two training sessions (2020-2021) resemble 2027, so the political features rest on little data. This is disclosed, not modeled: no change was made for it.
- **Calibration bins.** Some reliability bins are off by more than chance explains. In the backtest (§5): at filing, 20-40% forecasts run 3-4 points low and 50-60% about 4 points high; at launch, 10-40% forecasts run 3-6 points low; at crossover eve, 10-30% forecasts run 8-9 points high. In the 2026 test (§6) the model was overconfident in the 80-90% bin late in the session: 0.862 forecast vs 0.777 observed at crossover eve (584 bills), and 0.878 vs 0.702 on adjournment eve (84 bills). No calibrator is applied.
- **Companion bills.** Identical House and Senate bills usually share a fate. They are matched on title (D-42), and every interval resamples them together, but a match on title can miss companions whose titles differ.
- **Selection optimism.** The configuration was chosen on the same folds that report its scores, and two rules were set after those scores were seen: the governor-stage rule (D-08) and the 0.0005 minimum gain for optional features (it changed only P4's logistic model, by 0.00001). The 2026 test (§6) is the unbiased estimate. It was better than the backtest mean at three checkpoints and worse at crossover eve.
- **No nested selection.** A nested backtest, choosing each fold's configuration on earlier folds only, would measure that optimism. It was not run.
- **Early stopping is unweighted.** LightGBM's number of trees is chosen on the last training session's unweighted log loss, while the fits use the D-54 row weights. Fixing it means rerunning the tree search.

## 9. Versioning
- **v1.0** is fitted on 2016-2026 with the configuration chosen on the 2019-2025 backtests, then frozen before day 1 of 2027 (D-06). Its forecasts are published with `model_version` and kept in the immutable audit log (invariant 5).
- **Any later change** (a new feature, a new calibrator) ships as a new version, scored separately from v1.0 (invariant 4).

