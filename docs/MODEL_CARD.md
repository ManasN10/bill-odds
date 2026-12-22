# Model card: Bill Odds forecasts

**Status:** in development (v1.0 is frozen before the 2027 session opens). This card grows with the work. Section 1 (the problem) and section 2 (validation design and baselines) are written; intended use, data, metrics, subgroup results, limitations and versioning are added once the models are trained and tested.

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

Measured on the training sessions 2016-2025 (the 2026 test session is never read), the four stage models have these training sets:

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
- **The one-time test.** The 2026 session is scored once, after the model is frozen (D-06). No fold, tuning step or baseline reads it; `model/splits.py` refuses it outside that one run.
  - **What has been seen of 2026.** Aggregate 2026 outcomes (bills passed, enacted and vetoed) were seen in the early data checks and are quoted in D-08 and `docs/RECON.md`. No model, baseline or tuning step has read 2026. Until the test is logged, no modeling choice may cite 2026 outcomes, and the governor-stage model (D-08) is chosen on the 2019-2025 folds only.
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
