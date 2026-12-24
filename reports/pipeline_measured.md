# Pipeline measurements, 2026-12-24

The numbers in the README's "Pipeline, measured" and "Tests" sections, with the commands that
produced them. Measured once on the owner's Apple-silicon MacBook, on the local archive as of
2026-12-24. Rerun the commands to update them; nothing here is estimated.

## Full warehouse rebuild

```
/usr/bin/time -l uv run python -m ingest.build_warehouse
```

| Measure | Value | Line of the output |
|---|---|---|
| Wall clock | 71.9 s | `71.92 real` |
| Peak memory | 3.05 GB | `3045654528  maximum resident set size` |
| dbt nodes | 66 passing | `Done. PASS=66 WARN=0 ERROR=0 SKIP=0` |
| dbt build alone | 69.7 s | `Finished running 5 seeds, 30 table models, 25 data tests, 5 unit tests, 1 view model in ... (69.74s)` |
| Sessions | 12 (2016-2027; 2021 Special Session I folded into 2021) | `event=config_written ... sessions=12`, `dim_session rows=12` |

Rows per model, from the build's own log (`event=row_count`):

```
action_patterns                       180
committee_names                        39
dim_bill                            37061
dim_committee                         300
dim_committee_crosswalk                39
dim_member                           1707
dim_member_crosswalk                  225
dim_session                            12
fact_bill_event                    534283
fact_bill_version                   74034
fact_committee_stay                 48814
fact_docket                          5154
fact_patron                        155917
fact_vote                          102551
feat_bill_day                     1160071
history_corrections                     8
label_bill_outcome                  24955
label_committee_fate                41498
label_stage_timeline                45869
mart_committee_bi                     284
mart_legislator_bi                   1707
mart_session_funnel                    48
mart_topic_velocity                     0
member_crosswalk_manual                 2
member_party_overrides                  3
spine_bill_day                    1160071
stg_action_match                   114172
stg_history_unified                534283
stg_legiscan_history               322376
stg_legiscan_people                  1702
stg_legiscan_roll_calls             82186
stg_lis_history                    225940
stg_lis_members                       714
stg_lis_provisional_events            539
stg_roll_call_votes               4341131
stg_unmapped_actions                   22
```

## Sizes

```
du -sk data/raw data/warehouse/bronze          # 478112 and 31856 KiB
find data/raw -type f | wc -l                  # 414
find data/warehouse/bronze -name '*.parquet' | wc -l   # 164
ls -l data/warehouse/bill_odds.duckdb          # 266088448 bytes
```

Bronze rows, summed over its 24 tables with DuckDB (`read_parquet('<table>/**/*.parquet',
union_by_name=true)`): 5,465,098.

Warehouse rows by layer, summed from `duckdb_tables()` by name prefix: staging (`stg_`, 10
tables) 5,623,065; dimensions (`dim_`, 6) 39,344; facts (`fact_`, 6) 920,753; daily spine 1,160,071;
features 1,160,071; labels (`label_`, 3) 112,322; marts (`mart_`, 3) 2,039.

The DuckDB file is not byte-identical between builds (its internal layout varies); its tables
are: `tests/test_build_warehouse.py::test_warehouse_builds_identically_twice` hashes every table
and view of two builds.

## Test counts

| Suite | Command | Result |
|---|---|---|
| Python, fast | `uv run pytest -q -m "not slow and not network"` | 598 passed |
| Python, slow | `uv run pytest -q -m slow` | 42 passed (18 min 31 s) |
| Python, network | `uv run pytest -q -m network` (collect only) | 1 test |
| dbt | inside the rebuild above | 25 data tests and 5 unit tests passed |
| Website unit tests | `cd web && npx vitest run` | 181 passed |
| End to end | `cd web && npm run build && npx playwright test` | 145 passed, 9 skipped (154) |
