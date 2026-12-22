# Stage-model selection

Written by `python -m model.train select`; do not edit by hand. Scores are stage-level
log loss on the rows each stage model covers, out of fold, mean over the folds
2019-2025 (each fold once; folds 2019-2022 are scored on LegiScan-sourced labels).
The 2026 test session is not read.

Rules (D-08 as amended, D-55): the congestion ratio is kept only when it lowers the
mean by at least 0.0005 against the best configuration without it; every
stage, P4 included, takes the lowest mean, so the blend wins only when it beats both.

## P1

| model | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | mean |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| blend (chosen) | 0.5104 | 0.6311 | 0.4732 | 0.5444 | 0.4938 | 0.5497 | 0.4642 | 0.5238 |
| linear | 0.5130 | 0.6566 | 0.4808 | 0.5475 | 0.5052 | 0.5575 | 0.4670 | 0.5325 |
| tree | 0.5255 | 0.6170 | 0.4930 | 0.5546 | 0.4926 | 0.5497 | 0.4679 | 0.5286 |

- congestion gain in mean log loss: linear +0.00435 (kept); tree -0.00716 (dropped)

- linear: `{"C": 0.1, "congestion": true, "half_life": 1.0, "kind": "linear"}`

- tree: `{"bagging_fraction": 1.0, "congestion": false, "early_stopping": 50, "feature_fraction": 0.4, "half_life": 1.0, "kind": "tree", "lambda_l2": 0.0, "learning_rate": 0.1, "max_rounds": 3000, "min_data_in_leaf": 3000, "monotone_increasing": [], "num_leaves": 15}`

## P2

| model | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | mean |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| blend (chosen) | 0.2589 | 0.2963 | 0.2205 | 0.2927 | 0.2634 | 0.3564 | 0.3289 | 0.2882 |
| linear | 0.2606 | 0.3012 | 0.2168 | 0.2972 | 0.2655 | 0.3598 | 0.3296 | 0.2901 |
| tree | 0.2636 | 0.2987 | 0.2416 | 0.2934 | 0.2654 | 0.3583 | 0.3333 | 0.2935 |

- congestion gain in mean log loss: linear +0.00194 (kept); tree -0.00048 (dropped)

- linear: `{"C": 0.01, "congestion": true, "half_life": 4.0, "kind": "linear"}`

- tree: `{"bagging_fraction": 0.7, "congestion": false, "early_stopping": 50, "feature_fraction": 0.6, "half_life": 4.0, "kind": "tree", "lambda_l2": 0.0, "learning_rate": 0.03, "max_rounds": 3000, "min_data_in_leaf": 1000, "monotone_increasing": [], "num_leaves": 15}`

## P3

| model | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | mean |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| blend (chosen) | 0.3597 | 0.3687 | 0.3489 | 0.5159 | 0.4124 | 0.3981 | 0.3466 | 0.3929 |
| linear | 0.3701 | 0.3849 | 0.3613 | 0.5269 | 0.4189 | 0.4306 | 0.3542 | 0.4067 |
| tree | 0.3582 | 0.3637 | 0.3518 | 0.5153 | 0.4216 | 0.3803 | 0.3602 | 0.3930 |

- congestion gain in mean log loss: linear -0.00100 (dropped); tree -0.00320 (dropped)

- linear: `{"C": 0.001, "congestion": false, "half_life": null, "kind": "linear"}`

- tree: `{"bagging_fraction": 1.0, "congestion": false, "early_stopping": 50, "feature_fraction": 0.6, "half_life": null, "kind": "tree", "lambda_l2": 0.0, "learning_rate": 0.1, "max_rounds": 3000, "min_data_in_leaf": 3000, "monotone_increasing": [], "num_leaves": 15}`

## P4

| model | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | mean |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| blend (chosen) | 0.1354 | 0.0852 | 0.0069 | 0.2319 | 0.0812 | 0.3434 | 0.3532 | 0.1767 |
| linear | 0.1320 | 0.1136 | 0.0093 | 0.2270 | 0.0942 | 0.3363 | 0.3574 | 0.1814 |
| tree | 0.1523 | 0.0747 | 0.0087 | 0.2443 | 0.0824 | 0.3616 | 0.3579 | 0.1831 |

- congestion gain in mean log loss: linear +0.00001 (dropped); tree -0.01049 (dropped)

- linear: `{"C": 0.001, "congestion": false, "half_life": null, "kind": "linear"}`

- tree: `{"bagging_fraction": 1.0, "congestion": false, "early_stopping": 50, "feature_fraction": 0.6, "half_life": null, "kind": "tree", "lambda_l2": 0.0, "learning_rate": 0.1, "max_rounds": 3000, "min_data_in_leaf": 3000, "monotone_increasing": [], "num_leaves": 7}`
