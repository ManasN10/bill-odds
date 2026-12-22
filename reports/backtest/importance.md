# Global importance

Written by `python -m model.explain --importance`. Mean |contribution| in
log-odds per factor group and stage model, over the rows each stage model
covers in the 2025 backtest session (models fitted on
2016-2024).

| group | P1 | P2 | P3 | P4 |
|---|---:|---:|---:|---:|
| activity | 0.126 | 0.038 | 0.270 | 0.091 |
| calendar | 0.187 | 0.111 | 0.030 | 0.180 |
| chamber | 0.072 | 0.069 | 0.197 | 0.020 |
| committee | 0.308 | 0.530 | 0.162 | 0.187 |
| committee_workload | 0.117 | 0.477 | 0.066 | 0.020 |
| introduction | 0.034 | 0.019 | 0.058 | 0.016 |
| money_committee | 0.048 | 0.022 | 0.093 | 0.041 |
| patron_record | 0.281 | 0.101 | 0.045 | 0.071 |
| political_position | 0.603 | 0.078 | 0.017 | 1.651 |
| stage | 0.033 | 0.475 | 0.028 | 0.147 |
| subcommittee | 0.699 | 0.056 | 0.024 | 0.010 |
| votes | 0.177 | 0.211 | 0.271 | 1.070 |
