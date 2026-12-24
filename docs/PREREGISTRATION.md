# Pre-registration: how Bill Odds will be graded for the 2027 session

**Status: DRAFT for the owner's review, 2026-12-23. Committed as a draft on the release branch 2026-12-24 (D-66); not yet final.** Once it is committed to
`main` and to the `audit-log` branch (where it is attested, D-09), this document never
changes. Any amendment is a dated addendum at the end, and it says whether it was written
before or after the outcome it touches could be known.

It fixes, before the first 2027 forecast that counts is published, what is forecast, which
forecasts are graded, how they are graded, and what counts as success. The model is the frozen
v1.0.0, retrained through 2026 with the configuration tested once on 2026 (D-06, D-55). The
grading rules below are the same ones used on the 2019-2025 backtests and the 2026 test, so the
live grade can be read against them.

## 1. What is forecast (D-01)

- **Population.** Every House Bill and Senate Bill of the 2027 regular session (`20271`),
  including bills carried over from 2026 (flagged `is_carryover`). Joint and simple resolutions
  and budget bills are excluded (titled "Budget Bill", plus `config/excluded_bills.yaml`).
  Carryovers that were resolved before day 1 are never forecast (D-24).
- **Primary target: `enacted`.** The bill number received a chapter in the 2027 Acts of
  Assembly: a governor's signature, law without a signature, a veto override, or accepted
  governor's amendments.
- **Terminal classes.** `enacted`; `failed` (killed, passed by indefinitely, left in committee
  at a deadline, stricken, defeated, veto sustained); `incorporated` (into another bill). For
  the primary target `incorporated` counts as 0. A bill is known to be incorporated only after
  the fact, so dropping such bills would be selection on the outcome (D-01).
- **Secondary target: `policy_enacted`.** Enacted, or incorporated into a bill that was enacted
  (D-53: incorporation only, not identical bills). It is NULL while a bill or its survivor is
  open, so a published 0 can never later become 1.
- **Stage probabilities.** Each forecast also gives P1 (clears its first committee), P2 (passes
  its chamber of origin), P3 (passes both chambers), and P4 (becomes law given passage). The
  headline is P(enacted).

## 2. Which forecasts are graded (D-10)

A forecast is graded only if it is recorded in the audit log (D-09). Each checkpoint is an
**as-of day**, the day whose data a forecast uses, not the time it was published. A
checkpoint's forecast for a bill is the last snapshot in the audit log for that as-of day.
Each checkpoint grades **only the bills still open on that day**, on the primary target.

| Checkpoint | Which forecast | Definition (D-54) |
|---|---|---|
| `at_filing` | each bill's first published forecast | the first forecast row of the bill |
| `launch` | the forecast as of the day before day 1 | `session_day = 0`: as of Tuesday, Jan 12, 2027 |
| `crossover_eve` | the data behind the forecast published on crossover morning | `days_to_crossover = 1` |
| `adjournment_eve` | the morning of the last scheduled day | `days_to_adjournment = 1` |

- The calendar dates are those of `config/session_calendar.yaml` as known on the day (the
  scheduled end, never the realized end, D-43). Replacing an estimated date with the official
  one on Jan 13 is a data correction (D-17), logged with its time.
- A snapshot for an as-of day can be published on the following day: the as-of rule counts a
  day once the state's files for it are complete (D-50, D-58). The audit log's signed time
  shows when each snapshot was published.
- **Forecasts made before launch.** Bills prefiled before the pipeline went live have their
  first published forecast as their `at_filing` forecast. The audit log shows when that was.
  Forecasts that were only in a preview or rehearsal and never in the audit log are not graded.
- **Secondary views**, reported next to the primary ones and labelled as such: `policy_enacted`;
  excluding incorporated bills (a sensitivity analysis only, D-01); carryovers only.
- **Bills awaiting a committee referral (owner, D-61).** Before the session, the state lists
  some prefiled bills as "Committee Referral Pending". They are forecast and published like
  every other bill, with a note on the bill page that no committee is assigned yet and that
  the forecast uses no committee information. They stay in the `at_filing` grade: no bill is
  dropped. A second, **descriptive** breakdown reports the `at_filing` results separately for
  bills with and without a committee at their first forecast. "With a committee" means that
  the state's files that forecast used (named by hash in its snapshot manifest) show the bill
  referred to a committee. In past sessions almost every prefiled bill was referred on the day
  it was filed, so the bills without one are scored without information the model was trained
  with. The breakdown does not change the success criteria.

## 3. How forecasts are graded

- **Brier score** (mean squared error of the probability; lower is better) with its Murphy
  decomposition (reliability, resolution, uncertainty).
- **Brier skill score** against Baseline 3: 1 − Brier(model) / Brier(B3).
- **Log loss** of the published P(enacted). Each stage probability is clipped to [0.005, 0.995]
  before they are multiplied, and the product is clipped to the same range, so the published
  P(enacted) is never below 0.005 or above 0.995. The metric clips only at 1e-15, to keep the
  logarithm finite.
- **AUC** (how well the forecasts rank enacted bills above the others).
- **Calibration.** Reliability in 10 equal-width bins of the forecast ([0, 0.1), …, [0.9, 1.0]),
  each with its observed rate and a 95% Wilson interval, and the expected calibration error
  (ECE: the bill-weighted mean gap between forecast and observed rate across bins).
- **Confidence intervals.** 95% percentile intervals from 1,000 bootstrap resamples of
  **companion clusters**. Identical House and Senate companions usually share a fate, so they
  are resampled together; otherwise the intervals would be too narrow (D-42). Differences
  between the model and a baseline are paired: both are computed on the same resample.
- **By party** (neutrality check): calibration in the large (mean forecast minus observed rate)
  by patron party and by majority status at every checkpoint, next to B3's, with gaps over 5
  points flagged.

## 4. Baselines (fitted on 2016-2026, the production training sessions, without recency weights)

- **B1:** the share of training bills enacted. One rate for every bill.
- **B2:** P(enacted | current stage, short session).
- **B3:** P(enacted | current stage, patron in the majority, patron of the governor's party,
  unified government). At each checkpoint, B2 and B3 are fitted on the training bills open at
  that checkpoint and smoothed as in the backtest. B3 is the main benchmark: it is what an
  experienced observer knows from a bill's stage and its patron's position.

## 5. Success criteria

The model **succeeds** in 2027 if both hold:

1. **It beats B3 on Brier score at every checkpoint.** At each checkpoint the paired difference
   (model − B3) is below 0. At `at_filing` its 95% interval must also exclude zero (lie wholly
   below 0). At the other checkpoints the point difference must be below 0, and its interval is
   reported.
2. **It is calibrated at every checkpoint.** At each checkpoint separately, in every
   reliability bin with at least 50 graded bills, the observed enactment rate is within 5
   percentage points of the bin's mean forecast. The checkpoints are not pooled: the same bill
   is graded at several checkpoints, so a pooled bin would count it more than once (owner,
   D-61).

**How the 2026 test would have done against these criteria.** This is stated before any 2027
forecast is graded, so the bar is not lowered after the fact. The 2026 test (D-06,
`reports/test_2026/summary.md`) met criterion 1: the model beat B3 on Brier score at all four
checkpoints, with intervals that exclude zero. It would have **failed criterion 2 at every
checkpoint**. These are the bins with at least 50 bills that are more than 5 points off
(mean forecast vs observed rate, as rounded in the report):

| Checkpoint | Bin | Bills | Mean forecast | Observed | Gap (points) |
|---|---|---:|---:|---:|---:|
| at_filing | 0.2-0.3 | 146 | 0.240 | 0.295 | −5.5 |
| at_filing | 0.3-0.4 | 244 | 0.357 | 0.275 | +8.2 |
| at_filing | 0.4-0.5 | 348 | 0.448 | 0.394 | +5.4 |
| launch | 0.5-0.6 | 464 | 0.559 | 0.623 | −6.4 |
| crossover_eve | 0.8-0.9 | 584 | 0.862 | 0.777 | +8.5 |
| adjournment_eve | 0.8-0.9 | 84 | 0.878 | 0.702 | +17.6 |

A positive gap means the forecasts were too high (overconfident). v1.0.0 uses the same
configuration, retrained through 2026, so failing criterion 2 in 2027 is a likely outcome, and
it will be reported as plainly as any other result.

Every checkpoint and every metric is reported, whatever it shows. A failure is reported as
plainly as a success, with the same prominence.

## 6. Model versions (D-18)

- v1.0.0 is graded on every forecast it made, through the final scorecard, even if a later
  version replaces it on the site.
- Any change to features, training data, hyperparameters or calibration is a new version
  (v1.1.0, …). A new version is graded only on forecasts made after its release, at the
  checkpoints that fall after its release, and the scorecard shows each version separately.
  Versions are never pooled.
- The success criteria in section 5 apply to v1.0.0.

## 7. Data corrections (D-17)

- Replacing estimated calendar dates with official ones is a data correction. It is logged with
  a timestamp and does not change the model version.
- A fix to a data-pipeline bug that does not touch the model is allowed. Corrected forecasts are
  published going forward. Published snapshots are never rewritten, and the graded forecast at
  each checkpoint is the one that was published. An incident note goes on `/methodology`.
- A forecast that was never published because the pipeline held it (the as-of rule refused,
  D-58) is not graded; the last published one stands for that day.
- Outcomes are read from the official record (chapter numbers in the Acts of Assembly). A bill
  whose governor's deadline has passed without a recorded action stays "awaiting the official
  record" (D-56) and is graded once the record appears.

## 8. Interim scorecard at crossover (about Feb 10-12)

- **What is graded:** the P1 (clears first committee) and P2 (passes chamber of origin)
  forecasts made at the `at_filing` and `launch` checkpoints. Both have resolved for every bill
  by crossover, so early deaths do not bias the interim grade (D-10).
- **Metrics:** those of section 3, with intervals, for P1 and P2 separately.
- The headline P(enacted) stays marked "pending" until the final scorecard. The interim
  scorecard does not test the section 5 criteria, which are about P(enacted).

## 9. Final scorecard

- A preliminary scorecard after the reconvened session (about Apr 7), with unresolved bills
  listed and excluded from the preliminary grade.
- The final scorecard once every in-scope bill is resolved, about 30 days after the reconvened
  session.

## Addenda

(None yet. Each addendum is dated and says what it changes and why.)
