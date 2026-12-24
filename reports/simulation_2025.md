# The 2025 session through the live pipeline, 2026-12-24

What happens when a whole past session runs through the code that will run in 2027? This
report covers the replay of 2025, day by day, with `scripts/simulate_session.py`, and nine
injected faults with `scripts/simulate_faults.py`. Everything was measured on the owner's
MacBook. The run files are under `data/_local/sim_2025/`, which is not published. The method
and its limits are in `docs/DECISIONS.md`, D-67.

## What ran

| Step | Command | Result |
|---|---|---|
| Timing, 3 days | `... simulate_session.py --days 2025-01-07,2025-02-03,2025-02-21` | rc 0 each, 64-73 s a day |
| Full plan, 33 days | `... simulate_session.py` (after a crash: `--resume`) | rc 0 on all 33 days, nothing held, no sanity failure |
| Faults | `... simulate_session.py --faults` | 9 of 9 behaved as expected |
| Comparison | `... simulate_session.py --compare` | see below |

(`...` is the LightGBM wrapper: `DYLD_LIBRARY_PATH=$PWD/.venv/lib/python3.12/site-packages/sklearn/.dylibs PYTHONPATH=$PWD .venv/bin/python scripts/`.)

**The plan: 33 days, not 85.** Timing three days first gave 64-73 seconds a day, mostly the
as-of warehouse build. The whole session, Jan 6 to Apr 3 2025, would have taken about two
hours. The plan therefore runs every day of the first week, the days around each checkpoint
(crossover Feb 4, adjournment Feb 22), weekly days in between, and the end of the governor
period. The 33 days took 68-154 seconds each (median 89 s), 56 minutes in all. Forecasts per
day went from 656 (Jan 6) to 1,970 (Jan 19), then 1,069 after crossover, 916 after
adjournment, and 91 by Apr 3.

**The model** was the chain fitted on 2016-2024 only: the 2025 backtest fold's training
sessions. 2025 and 2026 were never used to fit it, and 2026 was not scored.

## What could not be rebuilt

- The hourly Bills, Docket and Vote files as they stood each day. Only the final 2025 files
  survive, so the replay writes one simulated Bills version per day from the final file.
- Real Last-Modified and fetch times. The replay supplies History at 9 PM Eastern and Bills at
  6 PM and 6:05 AM.
- Actions the clerks entered later with an earlier date.
- The undated Bills and Members fields, such as the patron and the committee of each version.
  They come from the one surviving version.

History is cut by action date. The leakage replays prove that cut equal to the full build.

## Faults

| Fault | Injected | What the pipeline did | OK |
|---|---|---|---|
| Stale History | History last written Feb 5, run on Feb 11 | rc 3, held: History 6 days old against the 2-day limit | yes |
| Missing file | no History.csv in bronze | rc 3, held, nothing written | yes |
| New column | the real History.csv plus one column | the ingest contract rejects it: "unexpected column 'New_Column'" | yes |
| Failed deploy, then retry | a deploy that never went live | the gate deploys the same inputs again, then skips once marked: `inputs_changed`, `inputs_changed`, `already_deployed` | yes |
| Two runs at once | two snapshots pushed from the same head | the first lands; the second is rejected as not a fast-forward, never forced | yes |
| Dropped run | the 06:17 tick on Mar 15 never runs | 07:17 runs the daily; 08:17 skips | yes |
| Late-night floor action | a Bills version at 11:30 PM on crossover day with one more action that day | as-of moves back to Feb 3 (`late_floor=True`) | yes |
| Bill count drop | 2% of 2,362 bills removed | sanity fails: "bill count fell from 2362 to 2314", nothing written to the audit log | yes |
| March clock change | runs and files either side of 2 AM, Mar 9 | 06:17 Eastern is 11:17 UTC before and 10:17 UTC after; History at 22:30 UTC covers the right day on each side | yes |

## Comparison with the committed 2025 backtest

**Per bill, on the three checkpoint days.** The bills are the same and the probabilities agree
to rounding. The largest difference is 5.0e-7; the site rounds to six decimals.

| Checkpoint | Day | Bills (backtest / replay) | Largest difference | Stage differences |
|---|---|---|---|---|
| launch | Jan 7 | 1,164 / 1,164 | 5.0e-7 | 0 |
| crossover_eve | Feb 3 | 1,734 / 1,734 | 5.0e-7 | 0 |
| adjournment_eve | Feb 21 | 926 / 926 | 5.0e-7 | 0 |

**The grade.** `model.grading.final` was run on the replay's audit log, with official outcomes.
The result is compared with `reports/backtest/2025/metrics.json`.

| Checkpoint | Bills | Brier (backtest / replay) | Log loss (backtest / replay) | AUC (backtest / replay) |
|---|---|---|---|---|
| at_filing | 1,992 | 0.21446 / 0.21362 | 0.61358 / 0.61172 | 0.6627 / 0.6644 |
| launch | 1,164 | 0.223577 / 0.223577 | 0.634303 / 0.634303 | 0.635141 / 0.635142 |
| crossover_eve | 1,734 | 0.100629 / 0.100629 | 0.321092 / 0.321092 | 0.926524 / 0.926524 |
| adjournment_eve | 926 | 0.080144 / 0.080144 | 0.270887 / 0.270887 | 0.930872 / 0.930872 |

**Every difference, explained.**
- *The last digits at launch, crossover_eve and adjournment_eve.* The published values are
  rounded to six decimals.
- *at_filing.* This checkpoint is each bill's first forecast. 1,214 of the 1,992 bills had
  their first forecast on the same day in both runs, and those agree to 5.0e-7. The other 778
  had a later first day in the replay:
  - 406 prefiled bills. The backtest grades their pre-session forecast, made up to 116 days
    earlier; the replay starts on Jan 6.
  - 371 bills filed Jan 13-18, days the 33-day plan skipped. Their first replay forecast is
    on Jan 19.
  - 1 bill whose first replay forecast is on Feb 1.

  A later forecast knows more, which is why the replay's at_filing scores slightly better. The
  model does not differ.

## What broke, and what was fixed

The replay found four bugs that would have stopped publishing in 2027. Each is fixed, with a
test that fails on the old code.

1. **A calendar key with no label** (`model/publish.py`). 2025's calendar has keys 2027's has
   not, such as `reconvened_return_deadline`. The site tree raised `KeyError`, so a key added
   to 2027's calendar on Jan 13 would have stopped the build. Now every key of every session
   has a label, and a test checks it.
2. **A renamed committee** (`model/reconcile.py`). The reconciliation found a bill's committee
   family through committees.json names. The House's 2027 name "Labor and Commerce" belongs to
   the family "Commerce and Labor", so every publish would have held once a 2027 bill was
   referred there. It now maps through the session's `dim_committee`.
3. **The clipped product** (`model/reconcile.py`). The reconciliation compared the unclipped
   product of the stage chances with P(law), which is clipped to [0.005, 0.995]. After
   crossover, 393 bills differed, so every publish would have held mid-session. It now
   compares the clipped product.
4. **A docket row with no number** (`model/publish.py`, the full run, Jan 19). `docket_on`
   used `arg_min(name, docket_no)`, which skips rows whose docket number is null: 322 of
   2,299 Senate rows in 2025. The bill's committee came out as None, and the publish stopped
   on the first such docket day. It now picks the row with `row_number()` and `NULLS LAST`.
   The run continued with `--resume` from Jan 19.

The launch audit found a fifth bug, in the as-of build: the undated-field cap had to be per
bill. A later download hid bills, and the live build's own assertion failed. It is fixed and
proven not to change the training warehouse (D-67). The replay's checkpoint days give the
same numbers before and after it.

## What this does not show

- That the hourly files behave like the simulated ones. 2027 is the first session whose hourly
  versions are archived.
- That GitHub Actions, the R2 bucket, Vercel and the email service work. The replay runs the
  pipeline's Python on this machine. The workflow itself is checked by its tests and linters,
  and by the first rehearsal.
- That 2027 will look like 2025. The same chain will be refitted on 2016-2026 for v1.0.
