# One-time test: 2026

Written by `python -m model.evaluate --run-test`; do not edit by hand.

Trained on 2016-2025 with the committed configuration (commit `ba19d8d034b837f75d93227ae2ece35ff0514778`), scored on every bill open in 2026 at each checkpoint. Judged by the rule written in D-06 before the test: beats B3 if both paired differences' 95% intervals (1,000 companion-cluster resamples) are below 0, loses if both are above 0, otherwise no clear difference. Nothing is retuned on this result.

| checkpoint | bills | Brier staged / B3 | staged - B3 Brier | log loss staged / B3 | staged - B3 log loss | AUC staged / B3 | ECE staged | result |
|---|---:|---|---|---|---|---|---|---|
| at_filing | 2362 | 0.2167 / 0.2342 | -0.0175 [-0.0220, -0.0135] | 0.6213 / 0.6610 | -0.0397 [-0.0497, -0.0304] | 0.701 / 0.621 | 0.033 [0.024, 0.057] | beats B3 |
| launch | 1533 | 0.2178 / 0.2333 | -0.0156 [-0.0205, -0.0106] | 0.6239 / 0.6592 | -0.0353 [-0.0464, -0.0238] | 0.692 / 0.616 | 0.037 [0.024, 0.064] | beats B3 |
| crossover_eve | 1807 | 0.1136 / 0.1315 | -0.0179 [-0.0243, -0.0119] | 0.3632 / 0.4089 | -0.0457 [-0.0632, -0.0278] | 0.868 / 0.834 | 0.047 [0.034, 0.064] | beats B3 |
| adjournment_eve | 1170 | 0.0415 / 0.0467 | -0.0052 [-0.0066, -0.0037] | 0.1594 / 0.1973 | -0.0379 [-0.0513, -0.0259] | 0.845 / 0.697 | 0.017 [0.009, 0.032] | beats B3 |

## Every model (Brier / log loss)

| checkpoint | staged | staged_linear | staged_tree | direct_lr | B1 | B2 | B3 |
|---|---|---|---|---|---|---|---|
| at_filing | 0.2167 / 0.6213 | 0.2178 / 0.6235 | 0.2193 / 0.6273 | 0.2393 / 0.6766 | 0.2549 / 0.7032 | 0.2584 / 0.7106 | 0.2342 / 0.6610 |
| launch | 0.2178 / 0.6239 | 0.2193 / 0.6271 | 0.2204 / 0.6296 | 0.2326 / 0.6613 | 0.2628 / 0.7192 | 0.2663 / 0.7265 | 0.2333 / 0.6592 |
| crossover_eve | 0.1136 / 0.3632 | 0.1178 / 0.3811 | 0.1104 / 0.3522 | 0.1356 / 0.4419 | 0.2826 / 0.7593 | 0.1304 / 0.4023 | 0.1315 / 0.4089 |
| adjournment_eve | 0.0415 / 0.1594 | 0.0413 / 0.1657 | 0.0420 / 0.1651 | 0.0475 / 0.1743 | 0.3485 / 0.8930 | 0.0496 / 0.2093 | 0.0467 / 0.1973 |

## Calibration (staged model)

### at_filing

| bin | bills | mean forecast | observed | Wilson 95% |
|---|---:|---:|---:|---|
| 0.0-0.1 | 53 | 0.064 | 0.057 | [0.019, 0.154] |
| 0.1-0.2 | 205 | 0.156 | 0.132 | [0.092, 0.185] |
| 0.2-0.3 | 146 | 0.240 | 0.295 | [0.227, 0.373] |
| 0.3-0.4 | 244 | 0.357 | 0.275 | [0.222, 0.334] |
| 0.4-0.5 | 348 | 0.448 | 0.394 | [0.344, 0.446] |
| 0.5-0.6 | 657 | 0.560 | 0.597 | [0.559, 0.633] |
| 0.6-0.7 | 679 | 0.640 | 0.641 | [0.604, 0.676] |
| 0.7-0.8 | 30 | 0.722 | 0.667 | [0.488, 0.808] |

Bins whose forecast is outside the Wilson interval: 2.

### launch

| bin | bills | mean forecast | observed | Wilson 95% |
|---|---:|---:|---:|---|
| 0.0-0.1 | 33 | 0.064 | 0.061 | [0.017, 0.196] |
| 0.1-0.2 | 126 | 0.158 | 0.151 | [0.099, 0.224] |
| 0.2-0.3 | 88 | 0.243 | 0.273 | [0.191, 0.374] |
| 0.3-0.4 | 145 | 0.359 | 0.324 | [0.253, 0.404] |
| 0.4-0.5 | 209 | 0.453 | 0.469 | [0.402, 0.537] |
| 0.5-0.6 | 464 | 0.559 | 0.623 | [0.578, 0.666] |
| 0.6-0.7 | 448 | 0.638 | 0.667 | [0.623, 0.709] |
| 0.7-0.8 | 20 | 0.713 | 0.650 | [0.433, 0.819] |

Bins whose forecast is outside the Wilson interval: 1.

### crossover_eve

| bin | bills | mean forecast | observed | Wilson 95% |
|---|---:|---:|---:|---|
| 0.0-0.1 | 435 | 0.009 | 0.000 | [0.000, 0.009] |
| 0.1-0.2 | 3 | 0.159 | 0.000 | [0.000, 0.561] |
| 0.2-0.3 | 1 | 0.261 | 0.000 | [0.000, 0.793] |
| 0.3-0.4 | 1 | 0.384 | 0.000 | [0.000, 0.793] |
| 0.4-0.5 | 3 | 0.460 | 0.667 | [0.208, 0.939] |
| 0.5-0.6 | 18 | 0.567 | 0.833 | [0.608, 0.942] |
| 0.6-0.7 | 44 | 0.662 | 0.682 | [0.534, 0.800] |
| 0.7-0.8 | 159 | 0.758 | 0.711 | [0.636, 0.776] |
| 0.8-0.9 | 584 | 0.862 | 0.777 | [0.742, 0.809] |
| 0.9-1.0 | 559 | 0.926 | 0.894 | [0.866, 0.917] |

Bins whose forecast is outside the Wilson interval: 3.

### adjournment_eve

| bin | bills | mean forecast | observed | Wilson 95% |
|---|---:|---:|---:|---|
| 0.7-0.8 | 4 | 0.773 | 0.250 | [0.046, 0.699] |
| 0.8-0.9 | 84 | 0.878 | 0.702 | [0.598, 0.790] |
| 0.9-1.0 | 1082 | 0.977 | 0.974 | [0.963, 0.982] |

Bins whose forecast is outside the Wilson interval: 2.

## By party (calibration-in-the-large: mean forecast - observed)

| checkpoint | group | value | bills | observed | gap staged | gap B3 |
|---|---|---|---:|---:|---|---|
| at_filing | patron_party | D | 1645 | 0.562 | 0.002 | -0.009 |
| at_filing | patron_party | R | 717 | 0.278 | 0.015 | 0.080 |
| at_filing | patron_is_majority | False | 717 | 0.278 | 0.015 | 0.080 |
| at_filing | patron_is_majority | True | 1645 | 0.562 | 0.002 | -0.009 |
| launch | patron_party | D | 1145 | 0.594 | -0.035 | -0.031 |
| launch | patron_party | R | 388 | 0.286 | -0.003 | 0.055 |
| launch | patron_is_majority | False | 388 | 0.286 | -0.003 | 0.055 |
| launch | patron_is_majority | True | 1145 | 0.594 | -0.035 | -0.031 |
| crossover_eve | patron_party | D | 1331 | 0.687 | 0.041 | 0.048 |
| crossover_eve | patron_party | R | 476 | 0.418 | 0.037 | 0.001 |
| crossover_eve | patron_is_majority | False | 476 | 0.418 | 0.037 | 0.001 |
| crossover_eve | patron_is_majority | True | 1331 | 0.687 | 0.041 | 0.048 |
| adjournment_eve | patron_party | D | 967 | 0.946 | 0.021 | -0.002 |
| adjournment_eve | patron_party | R | 203 | 0.980 | -0.003 | -0.055 |
| adjournment_eve | patron_is_majority | False | 203 | 0.980 | -0.003 | -0.055 |
| adjournment_eve | patron_is_majority | True | 967 | 0.946 | 0.021 | -0.002 |

## Secondary targets

| view | checkpoint | model | Brier | log loss | bills |
|---|---|---|---|---|---:|
| policy_enacted | at_filing | staged | 0.2171 | 0.6225 | 2362 |
| policy_enacted | at_filing | B3 | 0.2346 | 0.6619 | 2362 |
| policy_enacted | launch | staged | 0.2178 | 0.6244 | 1533 |
| policy_enacted | launch | B3 | 0.2331 | 0.6588 | 1533 |
| policy_enacted | crossover_eve | staged | 0.1128 | 0.3611 | 1807 |
| policy_enacted | crossover_eve | B3 | 0.1308 | 0.4071 | 1807 |
| policy_enacted | adjournment_eve | staged | 0.0415 | 0.1594 | 1170 |
| policy_enacted | adjournment_eve | B3 | 0.0467 | 0.1973 | 1170 |
| excluding_incorporated | at_filing | staged | 0.2152 | 0.6183 | 2276 |
| excluding_incorporated | at_filing | B3 | 0.2334 | 0.6593 | 2276 |
| excluding_incorporated | launch | staged | 0.2162 | 0.6209 | 1471 |
| excluding_incorporated | launch | B3 | 0.2320 | 0.6566 | 1471 |
| excluding_incorporated | crossover_eve | staged | 0.1129 | 0.3613 | 1805 |
| excluding_incorporated | crossover_eve | B3 | 0.1309 | 0.4073 | 1805 |
| excluding_incorporated | adjournment_eve | staged | 0.0415 | 0.1594 | 1170 |
| excluding_incorporated | adjournment_eve | B3 | 0.0467 | 0.1973 | 1170 |
