# Odds ratios of the logistic stage models

Written by `python -m model.odds_ratios`; do not edit by hand. Each stage's chosen
logistic configuration refitted on 2016-2025 (the 2026 test session is not read).
Odds ratio = exp(coefficient) per one standard deviation of the feature on the
training rows; 95% intervals from a bootstrap over companion clusters of whole bills (200 resamples). L2 shrinkage pulls every ratio toward 1.

Top 15 by |coefficient| per stage. Where the chosen stage model is a blend,
this is its logistic half.

**Read correlated features together.** Some features measure nearly the same thing (`committee_congestion` and `committee_backlog_as_of_d`; `last_vote_margin` and `min_margin_to_date`; the levels of `subcommittee_recommendation`). The model splits one effect between them, so one can show a ratio above 1 and its partner below 1. Interpret such a pair jointly, not one ratio at a time.

## P1 (20,781 bills in 17,538 clusters, 448,016 bill-days; chosen: blend; C=0.1, half-life 1.0)

| feature | odds ratio | 95% interval |
|---|---:|---|
| `subcommittee_recommendation=report` | 2.71 | [2.44, 3.10] |
| `committee_congestion` | 0.39 | [0.34, 0.44] |
| `min_margin_to_date` | 2.43 | [1.33, 3.50] |
| `subcommittee_recommendation=other` | 0.43 | [0.39, 0.46] |
| `subcommittee_recommendation=table` | 0.45 | [0.38, 0.51] |
| `patron_is_majority` | 2.19 | [2.00, 2.44] |
| `last_vote_margin` | 0.57 | [0.42, 1.03] |
| `subcommittee_recommendation=none` | 1.62 | [1.49, 1.80] |
| `committee_backlog_as_of_d` | 1.52 | [1.40, 1.66] |
| `subcommittee_recommendation=pbi` | 0.68 | [0.65, 0.72] |
| `patron_prior_pass_rate` | 1.44 | [1.37, 1.54] |
| `frac_of_session` | 0.71 | [0.57, 0.88] |
| `committee_prior_no_vote_death_rate` | 0.78 | [0.67, 0.88] |
| `patron_matches_governor_party` | 1.24 | [1.14, 1.36] |
| `unified_government` | 1.23 | [1.12, 1.39] |

## P2 (11,818 bills in 9,871 clusters, 292,167 bill-days; chosen: blend; C=0.01, half-life 4.0)

| feature | odds ratio | 95% interval |
|---|---:|---|
| `patron_is_majority` | 1.57 | [1.41, 1.76] |
| `current_stage=0` | 1.54 | [1.43, 1.67] |
| `current_stage=1` | 0.65 | [0.60, 0.70] |
| `committee_family=missing` | 1.50 | [1.45, 1.56] |
| `committee_backlog_as_of_d__missing` | 1.50 | [1.45, 1.56] |
| `committee_congestion__missing` | 1.50 | [1.45, 1.56] |
| `patron_matches_governor_party` | 1.44 | [1.26, 1.64] |
| `committee_congestion` | 0.71 | [0.69, 0.74] |
| `min_margin_to_date` | 1.39 | [1.25, 1.50] |
| `unified_government` | 1.36 | [1.16, 1.60] |
| `subcommittee_recommendation=table` | 0.76 | [0.72, 0.79] |
| `committee_family=S:Education and Health` | 0.78 | [0.73, 0.83] |
| `committee_family=S:General Laws and Technology` | 0.80 | [0.76, 0.84] |
| `patron_matches_governor_party*patron_is_majority` | 0.81 | [0.70, 0.97] |
| `patron_prior_pass_rate` | 1.23 | [1.14, 1.33] |

## P3 (10,664 bills in 8,864 clusters, 526,926 bill-days; chosen: blend; C=0.001, half-life none)

| feature | odds ratio | 95% interval |
|---|---:|---|
| `total_events_to_date` | 1.89 | [1.65, 2.14] |
| `min_margin_to_date` | 1.78 | [1.64, 1.93] |
| `floor_vote_count` | 1.53 | [1.34, 1.73] |
| `is_senate_bill` | 0.72 | [0.68, 0.76] |
| `patron_matches_governor_party*unified_government` | 1.39 | [1.30, 1.51] |
| `patron_is_majority*unified_government` | 1.39 | [1.30, 1.51] |
| `frac_of_session` | 1.33 | [1.20, 1.41] |
| `patron_matches_governor_party*patron_is_majority` | 0.76 | [0.66, 0.87] |
| `subcommittee_recommendation=table` | 0.79 | [0.77, 0.81] |
| `rereferred_to_money_committee` | 0.82 | [0.78, 0.88] |
| `subcommittee_recommendation=pbi` | 0.84 | [0.84, 0.85] |
| `patron_bills_this_session` | 0.84 | [0.79, 0.90] |
| `unified_government` | 0.84 | [0.74, 0.96] |
| `committee_family=H:Courts of Justice` | 0.85 | [0.82, 0.88] |
| `days_since_introduction` | 0.85 | [0.79, 0.92] |

## P4 (8,930 bills in 7,168 clusters, 669,612 bill-days; chosen: blend; C=0.001, half-life none)

| feature | odds ratio | 95% interval |
|---|---:|---|
| `patron_matches_governor_party` | 2.37 | [1.90, 3.09] |
| `last_vote_margin` | 1.88 | [1.75, 2.06] |
| `n_close_votes` | 0.56 | [0.49, 0.62] |
| `unified_government` | 1.73 | [1.39, 2.11] |
| `floor_vote_count` | 1.72 | [1.43, 2.07] |
| `patron_is_majority` | 0.61 | [0.48, 0.73] |
| `min_margin_to_date` | 1.60 | [1.41, 1.79] |
| `patron_matches_governor_party*patron_is_majority` | 1.44 | [1.14, 1.92] |
| `patron_matches_governor_party*unified_government` | 1.34 | [1.09, 1.67] |
| `patron_is_majority*unified_government` | 1.34 | [1.09, 1.67] |
| `patron_party=D` | 0.81 | [0.74, 0.87] |
| `patron_party=R` | 1.24 | [1.16, 1.34] |
| `patron_prior_pass_rate__missing` | 0.81 | [0.70, 0.90] |
| `total_events_to_date` | 1.21 | [1.06, 1.47] |
| `amendment_count` | 1.21 | [1.04, 1.39] |
