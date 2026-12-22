# Backtest summary

Written by `python -m model.evaluate --backtest`; do not edit by hand.

Rolling-origin folds 2019-2025: each fold is fitted on the sessions before it and
scored on its own session, at four checkpoints, counting each bill still open there
once (D-06, D-10, D-54). **Folds 2019-2022 are scored on LegiScan-sourced labels**,
2023-2025 on LIS labels (D-05). The 2026 test session has not been read.
Intervals are 95% bootstrap intervals over companion clusters of whole bills
(1,000 resamples; D-42 companion groups); means over folds count each fold once.

**These scores are somewhat optimistic.** The model configuration was chosen on these
same seven folds (D-55); the baselines were not tuned. The one-time 2026 test (D-06)
is the unbiased estimate.

## Chosen configuration

- **P1**: blend (stage log loss 0.5238; linear 0.5325, tree 0.5286, blend 0.5238); calibrator none
- **P2**: blend (stage log loss 0.2882; linear 0.2901, tree 0.2935, blend 0.2882); calibrator none
- **P3**: blend (stage log loss 0.3929; linear 0.4067, tree 0.3930, blend 0.3929); calibrator none
- **P4**: blend (stage log loss 0.1767; linear 0.1814, tree 0.1831, blend 0.1767); calibrator none
- **Headline calibrator**: none

Details: `reports/backtest/model_selection.md`, `model/selected_config.json`.

## Mean over the seven folds

| checkpoint | model | Brier | log loss | AUC | ECE | Brier skill vs B3 | vs B1 | vs B2 | bills |
|---|---|---|---|---|---|---|---|---|---:|
| at_filing | staged | 0.2259 [0.2234, 0.2284] | 0.6419 [0.6364, 0.6475] | 0.649 [0.639, 0.659] | 0.051 [0.048, 0.064] | 0.061 [0.051, 0.070] | 0.081 [0.071, 0.091] | 0.082 [0.072, 0.092] | 14120 |
| at_filing | staged_linear | 0.2267 [0.2240, 0.2296] | 0.6446 [0.6386, 0.6511] | 0.647 [0.636, 0.657] | 0.049 [0.047, 0.062] | 0.057 [0.046, 0.068] | 0.078 [0.067, 0.089] | 0.079 [0.068, 0.090] | 14120 |
| at_filing | staged_tree | 0.2293 [0.2268, 0.2318] | 0.6488 [0.6431, 0.6544] | 0.642 [0.632, 0.652] | 0.064 [0.060, 0.075] | 0.046 [0.038, 0.055] | 0.068 [0.058, 0.077] | 0.068 [0.059, 0.078] | 14120 |
| at_filing | direct_lr | 0.2366 [0.2332, 0.2401] | 0.6734 [0.6646, 0.6830] | 0.619 [0.609, 0.629] | 0.071 [0.068, 0.084] | 0.015 [0.000, 0.030] | 0.038 [0.024, 0.053] | 0.039 [0.025, 0.053] | 14120 |
| at_filing | B1 | 0.2464 [0.2445, 0.2483] | 0.6860 [0.6823, 0.6898] | 0.500 [0.500, 0.500] | 0.061 [0.052, 0.071] | -0.025 [-0.032, -0.019] | 0.000 [0.000, 0.000] | 0.000 [-0.003, 0.003] | 14120 |
| at_filing | B2 | 0.2464 [0.2447, 0.2480] | 0.6861 [0.6827, 0.6895] | 0.500 [0.500, 0.500] | 0.058 [0.051, 0.068] | -0.025 [-0.033, -0.018] | -0.000 [-0.004, 0.003] | 0.000 [0.000, 0.000] | 14120 |
| at_filing | B3 | 0.2404 [0.2380, 0.2427] | 0.6742 [0.6691, 0.6791] | 0.568 [0.559, 0.577] | 0.068 [0.060, 0.078] | 0.000 [0.000, 0.000] | 0.023 [0.017, 0.028] | 0.023 [0.016, 0.030] | 14120 |
| launch | staged | 0.2263 [0.2230, 0.2295] | 0.6433 [0.6360, 0.6502] | 0.651 [0.638, 0.663] | 0.054 [0.052, 0.070] | 0.068 [0.058, 0.079] | 0.086 [0.074, 0.098] | 0.086 [0.074, 0.098] | 9383 |
| launch | staged_linear | 0.2262 [0.2226, 0.2297] | 0.6438 [0.6356, 0.6515] | 0.650 [0.638, 0.662] | 0.049 [0.049, 0.066] | 0.069 [0.057, 0.081] | 0.086 [0.073, 0.100] | 0.086 [0.074, 0.099] | 9383 |
| launch | staged_tree | 0.2305 [0.2272, 0.2336] | 0.6521 [0.6448, 0.6591] | 0.643 [0.631, 0.655] | 0.066 [0.062, 0.081] | 0.051 [0.041, 0.061] | 0.070 [0.058, 0.081] | 0.069 [0.058, 0.080] | 9383 |
| launch | direct_lr | 0.2328 [0.2283, 0.2371] | 0.6605 [0.6504, 0.6705] | 0.635 [0.624, 0.647] | 0.077 [0.071, 0.091] | 0.041 [0.026, 0.057] | 0.059 [0.046, 0.075] | 0.059 [0.045, 0.074] | 9383 |
| launch | B1 | 0.2485 [0.2461, 0.2508] | 0.6902 [0.6854, 0.6949] | 0.500 [0.500, 0.500] | 0.058 [0.050, 0.070] | -0.023 [-0.031, -0.015] | 0.000 [0.000, 0.000] | -0.002 [-0.006, 0.002] | 9383 |
| launch | B2 | 0.2479 [0.2459, 0.2499] | 0.6891 [0.6851, 0.6932] | 0.500 [0.500, 0.500] | 0.062 [0.053, 0.074] | -0.021 [-0.030, -0.011] | 0.001 [-0.003, 0.006] | 0.000 [0.000, 0.000] | 9383 |
| launch | B3 | 0.2430 [0.2401, 0.2460] | 0.6796 [0.6735, 0.6859] | 0.558 [0.548, 0.569] | 0.069 [0.061, 0.082] | 0.000 [0.000, 0.000] | 0.020 [0.013, 0.027] | 0.019 [0.010, 0.027] | 9383 |
| crossover_eve | staged | 0.0948 [0.0905, 0.0989] | 0.3063 [0.2948, 0.3174] | 0.928 [0.922, 0.933] | 0.045 [0.044, 0.054] | 0.265 [0.245, 0.284] | 0.644 [0.628, 0.661] | 0.278 [0.257, 0.297] | 11250 |
| crossover_eve | staged_linear | 0.0965 [0.0921, 0.1007] | 0.3106 [0.2983, 0.3224] | 0.924 [0.918, 0.929] | 0.048 [0.045, 0.056] | 0.252 [0.230, 0.272] | 0.638 [0.621, 0.655] | 0.264 [0.242, 0.285] | 11250 |
| crossover_eve | staged_tree | 0.0966 [0.0925, 0.1005] | 0.3131 [0.3018, 0.3235] | 0.927 [0.922, 0.933] | 0.045 [0.045, 0.055] | 0.250 [0.231, 0.270] | 0.637 [0.621, 0.653] | 0.263 [0.244, 0.281] | 11250 |
| crossover_eve | direct_lr | 0.1142 [0.1094, 0.1185] | 0.3701 [0.3559, 0.3823] | 0.910 [0.904, 0.917] | 0.076 [0.072, 0.084] | 0.108 [0.081, 0.133] | 0.573 [0.555, 0.592] | 0.123 [0.097, 0.147] | 11250 |
| crossover_eve | B1 | 0.2674 [0.2653, 0.2693] | 0.7287 [0.7246, 0.7327] | 0.500 [0.500, 0.500] | 0.130 [0.121, 0.140] | -1.105 [-1.206, -1.026] | 0.000 [0.000, 0.000] | -1.071 [-1.162, -0.993] | 11250 |
| crossover_eve | B2 | 0.1351 [0.1309, 0.1394] | 0.4054 [0.3950, 0.4164] | 0.846 [0.839, 0.853] | 0.051 [0.044, 0.058] | -0.019 [-0.024, -0.014] | 0.487 [0.468, 0.505] | 0.000 [0.000, 0.000] | 11250 |
| crossover_eve | B3 | 0.1324 [0.1283, 0.1366] | 0.3967 [0.3864, 0.4071] | 0.856 [0.848, 0.863] | 0.038 [0.034, 0.046] | 0.000 [0.000, 0.000] | 0.497 [0.479, 0.515] | 0.018 [0.013, 0.023] | 11250 |
| adjournment_eve | staged | 0.0522 [0.0478, 0.0567] | 0.1826 [0.1688, 0.1977] | 0.894 [0.875, 0.913] | 0.039 [0.037, 0.048] | 0.228 [0.178, 0.273] | 0.844 [0.830, 0.857] | 0.257 [0.214, 0.302] | 6062 |
| adjournment_eve | staged_linear | 0.0545 [0.0501, 0.0591] | 0.1882 [0.1739, 0.2032] | 0.896 [0.877, 0.914] | 0.042 [0.039, 0.050] | 0.144 [0.058, 0.205] | 0.837 [0.823, 0.851] | 0.181 [0.110, 0.238] | 6062 |
| adjournment_eve | staged_tree | 0.0531 [0.0486, 0.0576] | 0.1926 [0.1775, 0.2094] | 0.882 [0.862, 0.901] | 0.043 [0.040, 0.051] | 0.249 [0.212, 0.287] | 0.841 [0.826, 0.854] | 0.275 [0.240, 0.312] | 6062 |
| adjournment_eve | direct_lr | 0.0688 [0.0635, 0.0743] | 0.2347 [0.2173, 0.2528] | 0.881 [0.862, 0.900] | 0.060 [0.056, 0.069] | -0.178 [-0.358, -0.054] | 0.796 [0.779, 0.813] | -0.108 [-0.251, -0.006] | 6062 |
| adjournment_eve | B1 | 0.3419 [0.3403, 0.3435] | 0.8800 [0.8768, 0.8832] | 0.500 [0.500, 0.500] | 0.497 [0.489, 0.505] | -5.021 [-5.791, -4.496] | 0.000 [0.000, 0.000] | -4.885 [-5.636, -4.389] | 6062 |
| adjournment_eve | B2 | 0.0916 [0.0852, 0.0979] | 0.3323 [0.3123, 0.3519] | 0.721 [0.699, 0.741] | 0.078 [0.071, 0.086] | -0.028 [-0.040, -0.017] | 0.719 [0.698, 0.740] | 0.000 [0.000, 0.000] | 6062 |
| adjournment_eve | B3 | 0.0875 [0.0815, 0.0935] | 0.2935 [0.2765, 0.3114] | 0.777 [0.759, 0.795] | 0.062 [0.056, 0.071] | 0.000 [0.000, 0.000] | 0.732 [0.712, 0.752] | 0.020 [0.009, 0.032] | 6062 |

Each checkpoint row is one open bill, so bills = rows here. Companion clusters resampled: at_filing 11,815, launch 8,194, crossover_eve 9,601, adjournment_eve 4,895.

## Against B3, the reference

Differences staged - B3 (negative is better), mean over folds, paired bootstrap:

| checkpoint | Brier difference | log loss difference |
|---|---|---|
| at_filing | -0.0146 [-0.0169, -0.0123] | -0.0324 [-0.0377, -0.0273] |
| launch | -0.0166 [-0.0194, -0.0141] | -0.0363 [-0.0425, -0.0307] |
| crossover_eve | -0.0377 [-0.0404, -0.0347] | -0.0904 [-0.0977, -0.0829] |
| adjournment_eve | -0.0353 [-0.0404, -0.0306] | -0.1109 [-0.1259, -0.0974] |

**On average over the seven folds, the staged model beats B3 at every checkpoint** (beating means both differences' intervals are below 0). At filing: mean log loss 0.6419 vs 0.6742, difference interval [-0.0377, -0.0273]; Brier 0.2259 vs 0.2404, interval [-0.0169, -0.0123].

**Not in every fold.** Folds where the staged model's Brier is worse than B3's (staged vs B3): at_filing 2020 (0.2560 vs 0.2535); launch 2020 (0.2553 vs 0.2517); adjournment_eve 2020 (0.0462 vs 0.0290), 2022 (0.0608 vs 0.0597). It is better in every other fold and checkpoint. Folds 2020 and 2021 are the unified-government sessions, the kind 2027 is: 2020 loses to B3 at: at_filing, launch, adjournment_eve; 2021 beats B3 at every checkpoint.

## Every fold (Brier / log loss)

### at_filing

| fold | labels | bills | base rate | staged | staged_linear | staged_tree | direct_lr | B1 | B2 | B3 |
|---|---|---:|---:|---|---|---|---|---|---|---|
| 2019 | LegiScan | 1998 | 0.424 | 0.2228 / 0.6341 | 0.2228 / 0.6342 | 0.2264 / 0.6434 | 0.2285 / 0.6489 | 0.2474 / 0.6882 | 0.2447 / 0.6826 | 0.2422 / 0.6791 |
| 2020 | LegiScan | 2826 | 0.455 | 0.2560 / 0.7097 | 0.2636 / 0.7296 | 0.2524 / 0.7010 | 0.2586 / 0.7172 | 0.2533 / 0.7001 | 0.2610 / 0.7169 | 0.2535 / 0.7006 |
| 2021 | LegiScan | 983 | 0.569 | 0.2144 / 0.6195 | 0.2143 / 0.6206 | 0.2254 / 0.6420 | 0.2439 / 0.7195 | 0.2739 / 0.7417 | 0.2643 / 0.7219 | 0.2417 / 0.6765 |
| 2022 | LegiScan | 2137 | 0.387 | 0.2265 / 0.6425 | 0.2226 / 0.6348 | 0.2350 / 0.6598 | 0.2232 / 0.6365 | 0.2379 / 0.6688 | 0.2372 / 0.6674 | 0.2430 / 0.6805 |
| 2023 | LIS | 1904 | 0.425 | 0.2229 / 0.6357 | 0.2242 / 0.6386 | 0.2245 / 0.6386 | 0.2301 / 0.6537 | 0.2447 / 0.6825 | 0.2455 / 0.6842 | 0.2469 / 0.6878 |
| 2024 | LIS | 2280 | 0.370 | 0.2240 / 0.6379 | 0.2247 / 0.6404 | 0.2262 / 0.6423 | 0.2492 / 0.7047 | 0.2347 / 0.6624 | 0.2332 / 0.6593 | 0.2322 / 0.6569 |
| 2025 | LIS | 1992 | 0.361 | 0.2144 / 0.6135 | 0.2146 / 0.6143 | 0.2150 / 0.6146 | 0.2225 / 0.6335 | 0.2328 / 0.6584 | 0.2385 / 0.6701 | 0.2235 / 0.6383 |

### launch

| fold | labels | bills | base rate | staged | staged_linear | staged_tree | direct_lr | B1 | B2 | B3 |
|---|---|---:|---:|---|---|---|---|---|---|---|
| 2019 | LegiScan | 1387 | 0.427 | 0.2215 / 0.6318 | 0.2193 / 0.6265 | 0.2265 / 0.6445 | 0.2219 / 0.6329 | 0.2480 / 0.6895 | 0.2454 / 0.6839 | 0.2420 / 0.6788 |
| 2020 | LegiScan | 1962 | 0.451 | 0.2553 / 0.7093 | 0.2636 / 0.7310 | 0.2507 / 0.6985 | 0.2589 / 0.7197 | 0.2524 / 0.6984 | 0.2584 / 0.7114 | 0.2517 / 0.6969 |
| 2021 | LegiScan | 713 | 0.599 | 0.2113 / 0.6132 | 0.2061 / 0.6016 | 0.2270 / 0.6461 | 0.2146 / 0.6223 | 0.2800 / 0.7540 | 0.2674 / 0.7282 | 0.2438 / 0.6809 |
| 2022 | LegiScan | 1284 | 0.407 | 0.2291 / 0.6483 | 0.2258 / 0.6416 | 0.2371 / 0.6654 | 0.2289 / 0.6485 | 0.2414 / 0.6759 | 0.2418 / 0.6767 | 0.2476 / 0.6901 |
| 2023 | LIS | 1350 | 0.424 | 0.2168 / 0.6222 | 0.2173 / 0.6236 | 0.2188 / 0.6258 | 0.2206 / 0.6302 | 0.2444 / 0.6819 | 0.2462 / 0.6855 | 0.2484 / 0.6912 |
| 2024 | LIS | 1523 | 0.372 | 0.2268 / 0.6441 | 0.2272 / 0.6464 | 0.2290 / 0.6485 | 0.2536 / 0.7184 | 0.2352 / 0.6633 | 0.2340 / 0.6609 | 0.2339 / 0.6603 |
| 2025 | LIS | 1164 | 0.388 | 0.2235 / 0.6342 | 0.2242 / 0.6357 | 0.2242 / 0.6357 | 0.2308 / 0.6512 | 0.2378 / 0.6686 | 0.2421 / 0.6773 | 0.2332 / 0.6587 |

### crossover_eve

| fold | labels | bills | base rate | staged | staged_linear | staged_tree | direct_lr | B1 | B2 | B3 |
|---|---|---:|---:|---|---|---|---|---|---|---|
| 2019 | LegiScan | 1668 | 0.507 | 0.0815 / 0.2655 | 0.0829 / 0.2683 | 0.0821 / 0.2722 | 0.0979 / 0.3275 | 0.2691 / 0.7327 | 0.1151 / 0.3512 | 0.1155 / 0.3517 |
| 2020 | LegiScan | 1975 | 0.650 | 0.1056 / 0.3361 | 0.1080 / 0.3431 | 0.1078 / 0.3412 | 0.1482 / 0.4664 | 0.2996 / 0.7945 | 0.1132 / 0.3638 | 0.1115 / 0.3599 |
| 2021 | LegiScan | 867 | 0.644 | 0.0905 / 0.3040 | 0.0917 / 0.3096 | 0.0938 / 0.3173 | 0.1081 / 0.3560 | 0.2889 / 0.7722 | 0.1010 / 0.3301 | 0.0992 / 0.3222 |
| 2022 | LegiScan | 1686 | 0.489 | 0.0905 / 0.2898 | 0.0934 / 0.2952 | 0.0903 / 0.2927 | 0.1067 / 0.3452 | 0.2556 / 0.7046 | 0.1313 / 0.3918 | 0.1311 / 0.3904 |
| 2023 | LIS | 1617 | 0.501 | 0.0960 / 0.3077 | 0.0979 / 0.3096 | 0.0968 / 0.3121 | 0.1097 / 0.3525 | 0.2584 / 0.7103 | 0.1497 / 0.4405 | 0.1451 / 0.4247 |
| 2024 | LIS | 1703 | 0.495 | 0.0987 / 0.3199 | 0.1024 / 0.3317 | 0.0976 / 0.3149 | 0.1113 / 0.3596 | 0.2570 / 0.7075 | 0.1693 / 0.4891 | 0.1646 / 0.4744 |
| 2025 | LIS | 1734 | 0.415 | 0.1007 / 0.3212 | 0.0990 / 0.3166 | 0.1081 / 0.3412 | 0.1176 / 0.3835 | 0.2429 / 0.6789 | 0.1663 / 0.4715 | 0.1599 / 0.4535 |

### adjournment_eve

| fold | labels | bills | base rate | staged | staged_linear | staged_tree | direct_lr | B1 | B2 | B3 |
|---|---|---:|---:|---|---|---|---|---|---|---|
| 2019 | LegiScan | 757 | 0.923 | 0.0478 / 0.1624 | 0.0451 / 0.1527 | 0.0516 / 0.1777 | 0.0462 / 0.1726 | 0.3784 / 0.9565 | 0.0663 / 0.2459 | 0.0647 / 0.2296 |
| 2020 | LegiScan | 1116 | 0.975 | 0.0462 / 0.1600 | 0.0630 / 0.2003 | 0.0367 / 0.1482 | 0.1240 / 0.4168 | 0.3765 / 0.9514 | 0.0320 / 0.1544 | 0.0290 / 0.1410 |
| 2021 | LegiScan | 575 | 0.911 | 0.0294 / 0.1012 | 0.0307 / 0.1024 | 0.0287 / 0.1011 | 0.0243 / 0.0887 | 0.3427 / 0.8813 | 0.0669 / 0.2213 | 0.0782 / 0.2581 |
| 2022 | LegiScan | 858 | 0.930 | 0.0608 / 0.2370 | 0.0614 / 0.2418 | 0.0622 / 0.2601 | 0.0602 / 0.2251 | 0.3325 / 0.8600 | 0.0618 / 0.2313 | 0.0597 / 0.2143 |
| 2023 | LIS | 836 | 0.969 | 0.0278 / 0.1116 | 0.0286 / 0.1148 | 0.0297 / 0.1217 | 0.0276 / 0.1100 | 0.3435 / 0.8824 | 0.0345 / 0.1473 | 0.0351 / 0.1464 |
| 2024 | LIS | 994 | 0.784 | 0.0733 / 0.2352 | 0.0729 / 0.2354 | 0.0770 / 0.2463 | 0.1045 / 0.3095 | 0.3084 / 0.8114 | 0.1905 / 0.6680 | 0.1776 / 0.5554 |
| 2025 | LIS | 926 | 0.778 | 0.0802 / 0.2710 | 0.0800 / 0.2700 | 0.0856 / 0.2935 | 0.0947 / 0.3202 | 0.3110 / 0.8168 | 0.1890 / 0.6582 | 0.1685 / 0.5099 |

## Murphy decomposition (staged model, mean over folds)

Brier = reliability - resolution + uncertainty (+ a binning remainder).

| checkpoint | Brier | reliability | resolution | uncertainty | remainder |
|---|---|---|---|---|---|
| at_filing | 0.2259 | 0.0043 | 0.0188 | 0.2404 | -0.0000 |
| launch | 0.2263 | 0.0049 | 0.0198 | 0.2413 | -0.0001 |
| crossover_eve | 0.0948 | 0.0073 | 0.1546 | 0.2428 | -0.0007 |
| adjournment_eve | 0.0522 | 0.0077 | 0.0420 | 0.0877 | -0.0012 |

## Reliability (staged model, folds pooled)

Plots: `reports/backtest/reliability_<checkpoint>.svg`.

**Bins whose mean forecast is outside the 95% Wilson interval of the observed rate** (a known limitation; no calibrator is applied, D-55):

- at_filing: 0.2-0.3 (2278 bills: forecast 0.254, observed 0.291); 0.3-0.4 (3106 bills: forecast 0.352, observed 0.386); 0.5-0.6 (2612 bills: forecast 0.546, observed 0.509); 0.8-0.9 (6 bills: forecast 0.846, observed 0.500)
- launch: 0.1-0.2 (719 bills: forecast 0.156, observed 0.189); 0.2-0.3 (1645 bills: forecast 0.253, observed 0.308); 0.3-0.4 (2012 bills: forecast 0.351, observed 0.393)
- crossover_eve: 0.0-0.1 (3345 bills: forecast 0.012, observed 0.000); 0.1-0.2 (275 bills: forecast 0.153, observed 0.076); 0.2-0.3 (254 bills: forecast 0.251, observed 0.157); 0.6-0.7 (439 bills: forecast 0.653, observed 0.583); 0.8-0.9 (2677 bills: forecast 0.861, observed 0.847)
- adjournment_eve: 0.1-0.2 (88 bills: forecast 0.168, observed 0.034); 0.2-0.3 (173 bills: forecast 0.246, observed 0.162); 0.3-0.4 (103 bills: forecast 0.348, observed 0.505); 0.4-0.5 (85 bills: forecast 0.451, observed 0.576); 0.5-0.6 (81 bills: forecast 0.551, observed 0.432); 0.8-0.9 (534 bills: forecast 0.858, observed 0.813)

### at_filing

| bin | bills | mean forecast | observed | Wilson 95% |
|---|---:|---:|---:|---|
| 0.0-0.1 | 73 | 0.078 | 0.041 | [0.014, 0.114] |
| 0.1-0.2 | 979 | 0.159 | 0.160 | [0.139, 0.185] |
| 0.2-0.3 | 2278 | 0.254 | 0.291 | [0.272, 0.310] |
| 0.3-0.4 | 3106 | 0.352 | 0.386 | [0.369, 0.403] |
| 0.4-0.5 | 3492 | 0.450 | 0.439 | [0.423, 0.456] |
| 0.5-0.6 | 2612 | 0.546 | 0.509 | [0.490, 0.528] |
| 0.6-0.7 | 1321 | 0.642 | 0.617 | [0.590, 0.643] |
| 0.7-0.8 | 253 | 0.728 | 0.751 | [0.694, 0.800] |
| 0.8-0.9 | 6 | 0.846 | 0.500 | [0.188, 0.812] |

### launch

| bin | bills | mean forecast | observed | Wilson 95% |
|---|---:|---:|---:|---|
| 0.0-0.1 | 60 | 0.083 | 0.050 | [0.017, 0.137] |
| 0.1-0.2 | 719 | 0.156 | 0.189 | [0.162, 0.219] |
| 0.2-0.3 | 1645 | 0.253 | 0.308 | [0.286, 0.331] |
| 0.3-0.4 | 2012 | 0.351 | 0.393 | [0.372, 0.414] |
| 0.4-0.5 | 2303 | 0.450 | 0.445 | [0.424, 0.465] |
| 0.5-0.6 | 1628 | 0.546 | 0.547 | [0.522, 0.571] |
| 0.6-0.7 | 855 | 0.642 | 0.644 | [0.612, 0.676] |
| 0.7-0.8 | 161 | 0.727 | 0.727 | [0.653, 0.790] |

### crossover_eve

| bin | bills | mean forecast | observed | Wilson 95% |
|---|---:|---:|---:|---|
| 0.0-0.1 | 3345 | 0.012 | 0.000 | [0.000, 0.002] |
| 0.1-0.2 | 275 | 0.153 | 0.076 | [0.050, 0.114] |
| 0.2-0.3 | 254 | 0.251 | 0.157 | [0.118, 0.207] |
| 0.3-0.4 | 301 | 0.351 | 0.309 | [0.259, 0.363] |
| 0.4-0.5 | 291 | 0.449 | 0.419 | [0.364, 0.477] |
| 0.5-0.6 | 331 | 0.551 | 0.514 | [0.460, 0.567] |
| 0.6-0.7 | 439 | 0.653 | 0.583 | [0.536, 0.628] |
| 0.7-0.8 | 867 | 0.759 | 0.735 | [0.704, 0.763] |
| 0.8-0.9 | 2677 | 0.861 | 0.847 | [0.833, 0.860] |
| 0.9-1.0 | 2470 | 0.930 | 0.922 | [0.911, 0.932] |

### adjournment_eve

| bin | bills | mean forecast | observed | Wilson 95% |
|---|---:|---:|---:|---|
| 0.0-0.1 | 14 | 0.084 | 0.000 | [0.000, 0.215] |
| 0.1-0.2 | 88 | 0.168 | 0.034 | [0.012, 0.095] |
| 0.2-0.3 | 173 | 0.246 | 0.162 | [0.114, 0.224] |
| 0.3-0.4 | 103 | 0.348 | 0.505 | [0.410, 0.599] |
| 0.4-0.5 | 85 | 0.451 | 0.576 | [0.470, 0.676] |
| 0.5-0.6 | 81 | 0.551 | 0.432 | [0.330, 0.541] |
| 0.6-0.7 | 106 | 0.653 | 0.736 | [0.645, 0.810] |
| 0.7-0.8 | 183 | 0.755 | 0.792 | [0.728, 0.845] |
| 0.8-0.9 | 534 | 0.858 | 0.813 | [0.777, 0.844] |
| 0.9-1.0 | 4695 | 0.977 | 0.978 | [0.974, 0.982] |

## Stage-level forecasts (resolved by crossover; the interim scorecard)

| checkpoint | milestone | fold | bills | base rate | Brier | log loss | AUC | ECE |
|---|---|---|---:|---:|---|---|---|---|
| at_filing | M1 | 2019 | 1995 | 0.572 | 0.2087 | 0.6045 | 0.720 | 0.046 |
| at_filing | M1 | 2020 | 2825 | 0.576 | 0.2478 | 0.6896 | 0.586 | 0.083 |
| at_filing | M1 | 2021 | 983 | 0.704 | 0.1740 | 0.5288 | 0.748 | 0.068 |
| at_filing | M1 | 2022 | 2137 | 0.562 | 0.2195 | 0.6302 | 0.689 | 0.030 |
| at_filing | M1 | 2023 | 1904 | 0.628 | 0.1958 | 0.5785 | 0.727 | 0.034 |
| at_filing | M1 | 2024 | 2280 | 0.596 | 0.2173 | 0.6247 | 0.696 | 0.067 |
| at_filing | M1 | 2025 | 1992 | 0.610 | 0.1765 | 0.5329 | 0.793 | 0.042 |
| at_filing | M2 | 2019 | 1998 | 0.526 | 0.2187 | 0.6267 | 0.705 | 0.050 |
| at_filing | M2 | 2020 | 2825 | 0.528 | 0.2536 | 0.7018 | 0.576 | 0.088 |
| at_filing | M2 | 2021 | 983 | 0.660 | 0.1896 | 0.5651 | 0.732 | 0.068 |
| at_filing | M2 | 2022 | 2137 | 0.508 | 0.2249 | 0.6409 | 0.681 | 0.029 |
| at_filing | M2 | 2023 | 1904 | 0.573 | 0.2040 | 0.5966 | 0.727 | 0.035 |
| at_filing | M2 | 2024 | 2280 | 0.520 | 0.2301 | 0.6517 | 0.667 | 0.053 |
| at_filing | M2 | 2025 | 1992 | 0.537 | 0.1995 | 0.5847 | 0.751 | 0.032 |
| launch | M1 | 2019 | 1385 | 0.572 | 0.2122 | 0.6119 | 0.712 | 0.075 |
| launch | M1 | 2020 | 1962 | 0.568 | 0.2488 | 0.6922 | 0.593 | 0.094 |
| launch | M1 | 2021 | 713 | 0.728 | 0.1664 | 0.5126 | 0.759 | 0.085 |
| launch | M1 | 2022 | 1284 | 0.589 | 0.2181 | 0.6270 | 0.681 | 0.039 |
| launch | M1 | 2023 | 1350 | 0.624 | 0.1909 | 0.5672 | 0.747 | 0.037 |
| launch | M1 | 2024 | 1523 | 0.622 | 0.2174 | 0.6253 | 0.692 | 0.093 |
| launch | M1 | 2025 | 1164 | 0.663 | 0.1731 | 0.5249 | 0.782 | 0.051 |
| launch | M2 | 2019 | 1387 | 0.526 | 0.2205 | 0.6301 | 0.706 | 0.076 |
| launch | M2 | 2020 | 1962 | 0.519 | 0.2531 | 0.7014 | 0.587 | 0.091 |
| launch | M2 | 2021 | 713 | 0.684 | 0.1855 | 0.5573 | 0.730 | 0.075 |
| launch | M2 | 2022 | 1284 | 0.533 | 0.2271 | 0.6460 | 0.669 | 0.025 |
| launch | M2 | 2023 | 1350 | 0.573 | 0.1980 | 0.5832 | 0.748 | 0.051 |
| launch | M2 | 2024 | 1523 | 0.540 | 0.2341 | 0.6607 | 0.655 | 0.066 |
| launch | M2 | 2025 | 1164 | 0.592 | 0.2012 | 0.5884 | 0.733 | 0.046 |

## Breakdowns (staged model, folds pooled)

Calibration-in-the-large = mean forecast - observed rate; **flagged** when off by
more than 5 points. Topic is not available (no topic source for the live session,
D-45).

| checkpoint | group | value | bills | mean forecast | observed | gap | Brier |
|---|---|---|---:|---:|---:|---:|---:|
| at_filing | is_senate_bill | False | 8817 | 0.387 | 0.391 | -0.004 | 0.2186 |
| at_filing | is_senate_bill | True | 5303 | 0.462 | 0.461 | 0.001 | 0.2448 |
| at_filing | patron_party | D | 7831 | 0.407 | 0.439 | -0.032 | 0.2387 |
| at_filing | patron_party | R | 6289 | 0.425 | 0.391 | 0.035 | 0.2158 |
| at_filing | patron_is_majority | False | 5960 | 0.356 | 0.332 | 0.025 | 0.2043 |
| at_filing | patron_is_majority | True | 8160 | 0.458 | 0.480 | -0.022 | 0.2461 |
| at_filing | is_carryover | False | 14118 | 0.415 | 0.417 | -0.002 | 0.2285 |
| at_filing | is_carryover | True | 2 | 0.489 | 0.000 | 0.489 **flagged** | 0.2389 |
| at_filing | is_prefiled | False | 2313 | 0.421 | 0.410 | 0.011 | 0.2343 |
| at_filing | is_prefiled | True | 11807 | 0.414 | 0.419 | -0.004 | 0.2273 |
| launch | is_senate_bill | False | 5819 | 0.382 | 0.405 | -0.023 | 0.2211 |
| launch | is_senate_bill | True | 3564 | 0.451 | 0.466 | -0.015 | 0.2426 |
| launch | patron_party | D | 5501 | 0.400 | 0.447 | -0.047 | 0.2394 |
| launch | patron_party | R | 3882 | 0.420 | 0.401 | 0.019 | 0.2150 |
| launch | patron_is_majority | False | 3734 | 0.350 | 0.342 | 0.008 | 0.2071 |
| launch | patron_is_majority | True | 5649 | 0.447 | 0.485 | -0.039 | 0.2439 |
| launch | is_carryover | False | 9381 | 0.408 | 0.428 | -0.020 | 0.2293 |
| launch | is_carryover | True | 2 | 0.489 | 0.000 | 0.489 **flagged** | 0.2389 |
| launch | is_prefiled | True | 9383 | 0.408 | 0.428 | -0.020 | 0.2293 |
| crossover_eve | is_senate_bill | False | 7755 | 0.451 | 0.444 | 0.007 | 0.0675 |
| crossover_eve | is_senate_bill | True | 3495 | 0.747 | 0.698 | 0.049 | 0.1573 |
| crossover_eve | patron_party | D | 6328 | 0.553 | 0.543 | 0.010 | 0.1067 |
| crossover_eve | patron_party | R | 4922 | 0.531 | 0.498 | 0.033 | 0.0809 |
| crossover_eve | patron_is_majority | False | 4532 | 0.453 | 0.436 | 0.018 | 0.0623 |
| crossover_eve | patron_is_majority | True | 6718 | 0.604 | 0.582 | 0.022 | 0.1177 |
| crossover_eve | is_carryover | False | 11250 | 0.543 | 0.523 | 0.020 | 0.0954 |
| crossover_eve | is_prefiled | False | 1831 | 0.546 | 0.516 | 0.030 | 0.1081 |
| crossover_eve | is_prefiled | True | 9419 | 0.543 | 0.525 | 0.018 | 0.0929 |
| adjournment_eve | is_senate_bill | False | 3495 | 0.898 | 0.896 | 0.001 | 0.0526 |
| adjournment_eve | is_senate_bill | True | 2567 | 0.894 | 0.890 | 0.004 | 0.0558 |
| adjournment_eve | patron_party | D | 3698 | 0.858 | 0.857 | 0.001 | 0.0689 |
| adjournment_eve | patron_party | R | 2364 | 0.955 | 0.951 | 0.004 | 0.0306 |
| adjournment_eve | patron_is_majority | False | 1895 | 0.963 | 0.960 | 0.003 | 0.0276 |
| adjournment_eve | patron_is_majority | True | 4167 | 0.866 | 0.864 | 0.002 | 0.0659 |
| adjournment_eve | is_carryover | False | 6062 | 0.896 | 0.894 | 0.002 | 0.0540 |
| adjournment_eve | is_prefiled | False | 992 | 0.912 | 0.909 | 0.002 | 0.0560 |
| adjournment_eve | is_prefiled | True | 5070 | 0.893 | 0.891 | 0.002 | 0.0536 |

## Political groups, fold by fold

Calibration-in-the-large (mean forecast - observed rate) per fold, staged model and
B3. 2020 and 2021 were sessions of unified government, like 2027.

| checkpoint | group | value | fold | bills | observed | gap staged | gap B3 |
|---|---|---|---|---:|---:|---:|---:|
| at_filing | patron_party | D | 2019 | 974 | 0.337 | -0.059 **flagged** | -0.089 |
| at_filing | patron_party | R | 2019 | 1024 | 0.508 | 0.011 | -0.051 |
| at_filing | patron_party | D | 2020 | 1875 | 0.507 | -0.165 **flagged** | -0.125 |
| at_filing | patron_party | R | 2020 | 951 | 0.351 | 0.049 | 0.030 |
| at_filing | patron_party | D | 2021 | 587 | 0.702 | -0.061 **flagged** | -0.195 |
| at_filing | patron_party | R | 2021 | 396 | 0.371 | 0.050 **flagged** | -0.020 |
| at_filing | patron_party | D | 2022 | 1061 | 0.358 | 0.105 **flagged** | 0.077 |
| at_filing | patron_party | R | 2022 | 1076 | 0.415 | 0.017 | -0.048 |
| at_filing | patron_party | D | 2023 | 896 | 0.364 | 0.050 **flagged** | 0.007 |
| at_filing | patron_party | R | 2023 | 1008 | 0.480 | 0.023 | -0.124 |
| at_filing | patron_party | D | 2024 | 1326 | 0.413 | -0.042 | 0.054 |
| at_filing | patron_party | R | 2024 | 954 | 0.310 | 0.055 **flagged** | -0.008 |
| at_filing | patron_party | D | 2025 | 1112 | 0.442 | 0.048 | 0.014 |
| at_filing | patron_party | R | 2025 | 880 | 0.259 | 0.054 **flagged** | 0.044 |
| at_filing | patron_is_majority | False | 2019 | 974 | 0.337 | -0.059 **flagged** | -0.089 |
| at_filing | patron_is_majority | True | 2019 | 1024 | 0.508 | 0.011 | -0.051 |
| at_filing | patron_is_majority | False | 2020 | 951 | 0.351 | 0.049 | 0.030 |
| at_filing | patron_is_majority | True | 2020 | 1875 | 0.507 | -0.165 **flagged** | -0.125 |
| at_filing | patron_is_majority | False | 2021 | 396 | 0.371 | 0.050 **flagged** | -0.020 |
| at_filing | patron_is_majority | True | 2021 | 587 | 0.702 | -0.061 **flagged** | -0.195 |
| at_filing | patron_is_majority | False | 2022 | 976 | 0.348 | 0.025 | 0.014 |
| at_filing | patron_is_majority | True | 2022 | 1161 | 0.419 | 0.091 **flagged** | 0.014 |
| at_filing | patron_is_majority | False | 2023 | 829 | 0.366 | 0.018 | -0.079 |
| at_filing | patron_is_majority | True | 2023 | 1075 | 0.472 | 0.049 | -0.050 |
| at_filing | patron_is_majority | False | 2024 | 954 | 0.310 | 0.055 **flagged** | -0.008 |
| at_filing | patron_is_majority | True | 2024 | 1326 | 0.413 | -0.042 | 0.054 |
| at_filing | patron_is_majority | False | 2025 | 880 | 0.259 | 0.054 **flagged** | 0.044 |
| at_filing | patron_is_majority | True | 2025 | 1112 | 0.442 | 0.048 | 0.014 |
| launch | patron_party | D | 2019 | 702 | 0.336 | -0.066 **flagged** | -0.090 |
| launch | patron_party | R | 2019 | 685 | 0.520 | -0.015 | -0.050 |
| launch | patron_party | D | 2020 | 1352 | 0.509 | -0.181 **flagged** | -0.122 |
| launch | patron_party | R | 2020 | 610 | 0.323 | 0.061 **flagged** | 0.064 |
| launch | patron_party | D | 2021 | 454 | 0.722 | -0.089 **flagged** | -0.214 |
| launch | patron_party | R | 2021 | 259 | 0.382 | 0.027 | -0.059 |
| launch | patron_party | D | 2022 | 658 | 0.397 | 0.084 **flagged** | 0.050 |
| launch | patron_party | R | 2022 | 626 | 0.419 | 0.006 | -0.046 |
| launch | patron_party | D | 2023 | 651 | 0.358 | 0.048 | 0.047 |
| launch | patron_party | R | 2023 | 699 | 0.485 | -0.003 | -0.134 |
| launch | patron_party | D | 2024 | 964 | 0.411 | -0.046 | 0.066 |
| launch | patron_party | R | 2024 | 559 | 0.306 | 0.055 **flagged** | -0.003 |
| launch | patron_party | D | 2025 | 720 | 0.442 | 0.039 | 0.022 |
| launch | patron_party | R | 2025 | 444 | 0.302 | 0.013 | 0.002 |
| launch | patron_is_majority | False | 2019 | 702 | 0.336 | -0.066 **flagged** | -0.090 |
| launch | patron_is_majority | True | 2019 | 685 | 0.520 | -0.015 | -0.050 |
| launch | patron_is_majority | False | 2020 | 610 | 0.323 | 0.061 **flagged** | 0.064 |
| launch | patron_is_majority | True | 2020 | 1352 | 0.509 | -0.181 **flagged** | -0.122 |
| launch | patron_is_majority | False | 2021 | 259 | 0.382 | 0.027 | -0.059 |
| launch | patron_is_majority | True | 2021 | 454 | 0.722 | -0.089 **flagged** | -0.214 |
| launch | patron_is_majority | False | 2022 | 564 | 0.392 | -0.015 | -0.025 |
| launch | patron_is_majority | True | 2022 | 720 | 0.419 | 0.093 **flagged** | 0.025 |
| launch | patron_is_majority | False | 2023 | 596 | 0.366 | 0.007 | -0.048 |
| launch | patron_is_majority | True | 2023 | 754 | 0.469 | 0.033 | -0.045 |
| launch | patron_is_majority | False | 2024 | 559 | 0.306 | 0.055 **flagged** | -0.003 |
| launch | patron_is_majority | True | 2024 | 964 | 0.411 | -0.046 | 0.066 |
| launch | patron_is_majority | False | 2025 | 444 | 0.302 | 0.013 | 0.002 |
| launch | patron_is_majority | True | 2025 | 720 | 0.442 | 0.039 | 0.022 |
| crossover_eve | patron_party | D | 2019 | 792 | 0.414 | 0.018 | -0.023 |
| crossover_eve | patron_party | R | 2019 | 876 | 0.591 | 0.040 | 0.002 |
| crossover_eve | patron_party | D | 2020 | 1319 | 0.721 | -0.109 **flagged** | -0.069 |
| crossover_eve | patron_party | R | 2020 | 656 | 0.508 | 0.021 | 0.002 |
| crossover_eve | patron_party | D | 2021 | 543 | 0.757 | 0.040 | 0.018 |
| crossover_eve | patron_party | R | 2021 | 324 | 0.454 | 0.042 | -0.009 |
| crossover_eve | patron_party | D | 2022 | 842 | 0.450 | 0.068 **flagged** | 0.049 |
| crossover_eve | patron_party | R | 2022 | 844 | 0.527 | 0.031 | 0.022 |
| crossover_eve | patron_party | D | 2023 | 796 | 0.410 | 0.071 **flagged** | 0.077 |
| crossover_eve | patron_party | R | 2023 | 821 | 0.590 | 0.026 | -0.019 |
| crossover_eve | patron_party | D | 2024 | 1011 | 0.541 | -0.015 | 0.103 |
| crossover_eve | patron_party | R | 2024 | 692 | 0.428 | 0.046 | -0.018 |
| crossover_eve | patron_party | D | 2025 | 1025 | 0.480 | 0.070 **flagged** | 0.093 |
| crossover_eve | patron_party | R | 2025 | 709 | 0.322 | 0.031 | 0.007 |
| crossover_eve | patron_is_majority | False | 2019 | 792 | 0.414 | 0.018 | -0.023 |
| crossover_eve | patron_is_majority | True | 2019 | 876 | 0.591 | 0.040 | 0.002 |
| crossover_eve | patron_is_majority | False | 2020 | 656 | 0.508 | 0.021 | 0.002 |
| crossover_eve | patron_is_majority | True | 2020 | 1319 | 0.721 | -0.109 **flagged** | -0.069 |
| crossover_eve | patron_is_majority | False | 2021 | 324 | 0.454 | 0.042 | -0.009 |
| crossover_eve | patron_is_majority | True | 2021 | 543 | 0.757 | 0.040 | 0.018 |
| crossover_eve | patron_is_majority | False | 2022 | 715 | 0.474 | -0.004 | -0.025 |
| crossover_eve | patron_is_majority | True | 2022 | 971 | 0.499 | 0.089 **flagged** | 0.079 |
| crossover_eve | patron_is_majority | False | 2023 | 644 | 0.470 | -0.018 | -0.037 |
| crossover_eve | patron_is_majority | True | 2023 | 973 | 0.521 | 0.093 **flagged** | 0.071 |
| crossover_eve | patron_is_majority | False | 2024 | 692 | 0.428 | 0.046 | -0.018 |
| crossover_eve | patron_is_majority | True | 2024 | 1011 | 0.541 | -0.015 | 0.103 |
| crossover_eve | patron_is_majority | False | 2025 | 709 | 0.322 | 0.031 | 0.007 |
| crossover_eve | patron_is_majority | True | 2025 | 1025 | 0.480 | 0.070 **flagged** | 0.093 |

## Secondary targets (mean over folds)

| view | checkpoint | model | Brier | log loss | bills |
|---|---|---|---|---|---:|
| policy_enacted | at_filing | staged | 0.2313 | 0.6540 | 14120 |
| policy_enacted | at_filing | B3 | 0.2470 | 0.6880 | 14120 |
| policy_enacted | launch | staged | 0.2331 | 0.6587 | 9383 |
| policy_enacted | launch | B3 | 0.2492 | 0.6927 | 9383 |
| policy_enacted | crossover_eve | staged | 0.0946 | 0.3059 | 11250 |
| policy_enacted | crossover_eve | B3 | 0.1323 | 0.3965 | 11250 |
| policy_enacted | adjournment_eve | staged | 0.0522 | 0.1826 | 6062 |
| policy_enacted | adjournment_eve | B3 | 0.0875 | 0.2935 | 6062 |
| excluding_incorporated | at_filing | staged | 0.2284 | 0.6475 | 13444 |
| excluding_incorporated | at_filing | B3 | 0.2447 | 0.6831 | 13444 |
| excluding_incorporated | launch | staged | 0.2298 | 0.6510 | 8912 |
| excluding_incorporated | launch | B3 | 0.2472 | 0.6885 | 8912 |
| excluding_incorporated | crossover_eve | staged | 0.0946 | 0.3058 | 11247 |
| excluding_incorporated | crossover_eve | B3 | 0.1323 | 0.3964 | 11247 |
| excluding_incorporated | adjournment_eve | staged | 0.0522 | 0.1826 | 6062 |
| excluding_incorporated | adjournment_eve | B3 | 0.0875 | 0.2935 | 6062 |

## Does the LegiScan history help? (D-05 sensitivity, not used for selection)

Chosen stage models, uncalibrated, trained on the full history (2016 on) or on LIS
sessions only (2023 on). Caveat: the LIS-only rows still carry prior-session features
(patron and committee rates) computed from 2021-2022 LegiScan labels, and fold 2024's
tree sizes come from the full-history fit, so this understates the LegiScan years'
contribution somewhat.

| fold | checkpoint | training | bills | Brier | log loss | AUC |
|---|---|---|---:|---|---|---|
| 2024 | at_filing | full_history | 2280 | 0.2240 | 0.6379 | 0.618 |
| 2024 | at_filing | lis_only | 2280 | 0.2362 | 0.6693 | 0.578 |
| 2024 | launch | full_history | 1523 | 0.2268 | 0.6441 | 0.608 |
| 2024 | launch | lis_only | 1523 | 0.2379 | 0.6733 | 0.574 |
| 2024 | crossover_eve | full_history | 1703 | 0.0987 | 0.3190 | 0.923 |
| 2024 | crossover_eve | lis_only | 1703 | 0.1077 | 0.3512 | 0.909 |
| 2024 | adjournment_eve | full_history | 994 | 0.0733 | 0.2350 | 0.955 |
| 2024 | adjournment_eve | lis_only | 994 | 0.1756 | 0.6859 | 0.737 |
| 2025 | at_filing | full_history | 1992 | 0.2144 | 0.6135 | 0.663 |
| 2025 | at_filing | lis_only | 1992 | 0.2147 | 0.6137 | 0.656 |
| 2025 | launch | full_history | 1164 | 0.2235 | 0.6342 | 0.635 |
| 2025 | launch | lis_only | 1164 | 0.2237 | 0.6342 | 0.632 |
| 2025 | crossover_eve | full_history | 1734 | 0.1007 | 0.3204 | 0.927 |
| 2025 | crossover_eve | lis_only | 1734 | 0.1152 | 0.3552 | 0.923 |
| 2025 | adjournment_eve | full_history | 926 | 0.0801 | 0.2712 | 0.931 |
| 2025 | adjournment_eve | lis_only | 926 | 0.1195 | 0.3744 | 0.904 |

## Calibration choices

Rolling: each fold's calibrator is fitted on earlier folds only; chosen by mean log
loss over folds 2020-2025 (fold 2019 has no earlier fold and stays uncalibrated).

| map | none | platt | isotonic | chosen |
|---|---|---|---|---|
| P1 | 0.5261 | 0.5298 | 0.5316 | none |
| P2 | 0.2930 | 0.2956 | 0.2962 | none |
| P3 | 0.3984 | 0.4089 | 0.4100 | none |
| P4 | 0.1817 | 0.2161 | 0.2157 | none |
| headline | 0.4623 | 0.4735 | 0.4719 | none |
