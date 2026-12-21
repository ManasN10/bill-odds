# `ingest/`: getting the raw data in, safely

This package downloads the Virginia legislature's data files, keeps a copy of every version it sees, checks each one against a written contract, and converts it into typed Parquet tables (the **bronze** layer). After this step, nothing downstream touches the network or sees a malformed file.

```
sources.py     where each file lives: the only place a URL is written
fetch.py       polite downloads, the write-once archive, the strict CSV parser
legiscan.py    the same for LegiScan's JSON datasets
validate.py    data contracts and the validation gate
to_parquet.py  bronze Parquet with provenance columns
run.py         the command line that runs the steps above in order
contracts/     one frozen YAML contract per (era, file), plus descriptions.yaml
```

Column-by-column meanings are in [`docs/DATA_DICTIONARY.md`](../docs/DATA_DICTIONARY.md), which is generated from `contracts/`. The decisions behind the choices below are in [`docs/DECISIONS.md`](../docs/DECISIONS.md) (D-05, D-21 to D-23, D-28, D-30, D-33, D-34).

## Running it

```sh
uv run python -m ingest.run --live                    # one pass over the live session (what the hourly job runs)
uv run python -m ingest.run --sessions 20271 --files Bills,History
uv run python -m ingest.run --backfill                # every closed session, LIS and LegiScan; resumable
uv run python -m ingest.run --legiscan-sessions 20271 # 2027 member party records (needs LEGISCAN_API_KEY)
uv run python -m ingest.run --backfill --rebuild-bronze  # rewrite bronze from validated files, no network
uv run python -m ingest.run --live --dry-run          # print the plan, download nothing
```

Each run ends with one `result` line per file (`archived`, `unchanged`, `absent`, `skipped`, `rebuilt`, `fetch_failed`, `contract_failed`) and a `done` line with the counts.

**Exit codes.** 0 means success or nothing changed, 2 a contract violation, 3 a fetch failure. If both happen in one run, 2 wins, because a broken contract needs a person and a fetch failure may fix itself by the next hour.

**One run at a time.** A run holds a file lock on `data/raw/.ingest.lock`, so the hourly job and a run started by hand never write the manifest at once.

**The hourly job.** Until the pipeline moves to CI (Phase 5), `scripts/install_hourly_archive.py --install` sets up a macOS launchd job that runs `scripts/hourly_archive.sh` at minute 7 of every hour. `--status` shows its last exit code, and `--uninstall` removes it. Logs go to `data/_local/logs/hourly/`.

## Where things go

```
data/raw/lis/{session}/{File}/{fetched_at:%Y%m%dT%H%M%SZ}__{sha256[:12]}.csv    every version ever fetched
data/raw/legiscan/{session}/{fetched_at}__{sha256[:12]}.zip                      every dataset ever fetched
data/raw/_manifest.jsonl          one line per fetch: url, status, etag, last_modified, sha256, changed, ...
data/raw/validated/...            the same files, copied here only once they pass their contract
data/warehouse/bronze/{table}/session_code={code}/part-{stamp}__{sha12}.parquet
```

All of `data/` is gitignored. The raw files must never be published (the LIS terms forbid redistributing them), and `scripts/check_no_raw_data.py` blocks any commit that tries.

Read bronze with DuckDB as `read_parquet('data/warehouse/bronze/bills/*/*.parquet', hive_partitioning=true, hive_types_autocast=false)`. Without `hive_types_autocast=false`, DuckDB turns `session_code` into a number.

**Stacked versions.** For 2027, the `bills`, `vote`, `docket`, `subdocket`, `sponsors` and `summaries` partitions hold every hourly version, one part each (D-34.4). A query that reads them without a filter counts every version. For the newest version, keep the rows whose `fetched_at_utc` equals the partition's maximum:

```sql
select * from read_parquet('data/warehouse/bronze/bills/session_code=20271/*.parquet')
qualify fetched_at_utc = max(fetched_at_utc) over ()
```

For the version known at time *t*, use the largest `fetched_at_utc` at or before *t*. Every other table, and every closed session, holds one version.

## How LIS structures its files

LIS publishes one folder per session. The folder name is the year plus a session type: `20271` is the 2027 regular session, and type 2 is Special Session I. Each folder holds up to 17 flat CSV files, and they fall into two kinds:

- **State files** describe how things stand *right now*. `Bills.csv` has one row per bill with its current status: the last action in each chamber, flags such as `Passed` and `Vetoed`, and the chapter number once the bill is enacted. `Sponsors`, `Members`, `Committees` and committee membership work the same way. Each new version overwrites the last.
- **Event files** describe what happened and when. `History.csv` has one row per action, such as a referral, a committee vote, a reading, passage or the governor's signature, each with a date. `Vote.csv` lists roll calls, and `Docket`/`Subdocket` list scheduled hearings.

A bill is identified by its session and number (`20271:HB1234`). Members have stable ids across sessions (`H0173`). Committee ids change when a committee is renamed, so Phase 2 joins them across sessions through a hand-made crosswalk.

There are two eras, served by two hosts. The new LIS writes to an Azure blob (2025 onward for us). Legacy LIS still serves 2022 to 2024 and no longer changes. Column names are nearly identical across the two, but date formats, encodings and some id formats differ. That is why every contract and date parser is per era.

## Why History lags the other files

LIS documents History as rebuilt **nightly**, and asks users to download the other files at most hourly during session, History at most nightly. In practice it lags much more: no session's `HISTORY.CSV` has been regenerated since **2026-07-30**. The 2027 History file holds only the copied 2026 histories of the bills carried over from 2026, and their fall committee actions appear only in `Bills.csv` (D-23).

So the most recent events, today's committee votes and floor passages, show up first as changes to the state files: a new `Last_house_action` in `Bills.csv`, a new roll call in `Vote.csv`, a bill added to a `Docket`. Phase 2 turns those changes into *provisional* events dated by the action date, and replaces them with the History rows once History catches up. Each event is counted only once.

## What a vote reference id links to

`History.csv` has a column `History_refid`. On a row that records a vote (an action with a tally such as `(64-Y 34-N 0-A)`), it holds the **vote id** of that roll call. The same id is the first field of a line in `Vote.csv`, followed by each member's id and vote (Y, N, X for not voting, A for abstain). It also appears in `VoteStatements.csv` (`History_RefID`), where members explain or correct a recorded vote. The vote id is what connects *which action* to *who voted how*.

In the new era, `History_refid` also holds other kinds of reference, depending on the action: a committee id on a referral, a subcommittee number, an agenda id, a draft id, a fiscal impact statement id, and, on "Incorporated by" rows, the number of the bill that absorbed this one. So Phase 2 joins History to `Vote.csv` only for vote-bearing actions. Not every vote has a roll call: in 2025 only 93.4% of History votes join (D-32), so member-level vote features must allow a missing roll call.

Vote-id formats differ by era and chamber. Legacy ids look like `H14V0011`. New-era ids are `26110262` for a House floor vote, `SV901` for a Senate floor vote, `H14V2610034` for a committee and `H14002V2610208` for a subcommittee.

## Why we archive every version

A state file forgets. When a bill moves, `Bills.csv` overwrites yesterday's "last action" with today's, and the old value is gone unless someone kept it. A forecast for date *d* may use only what was known on *d* (invariant 1), so the model needs that past state, and the only way to have it later is to keep it now. In 2027 it matters even more: while History is stale, the hourly copies of Bills, Vote and the dockets are the only record of *when* something happened.

So the archive is **write-once**. Every distinct version is saved under a name that holds its fetch time and content hash, and nothing is ever overwritten or deleted. Checking hourly costs LIS almost nothing, thanks to **conditional GETs**. We send back the `ETag` and `Last-Modified` the server gave us last time, and if nothing changed it answers `304 Not Modified` with no body. A `200` is not trusted to mean "changed" either: the body is hashed with SHA-256, and a hash we already have is not saved again.

For the live session, bronze also keeps every version of Bills, Vote, Docket, Subdocket, Sponsors and Summaries, stacked and tagged with `fetched_at_utc` (D-34.4). After the session we will own a true point-in-time history of 2027, which no public source offers.

## Why 2016-2022 come from LegiScan, and how the overlap check guards that choice

Neither LIS host has any file before 2022, and the Internet Archive holds none either. Training on LIS alone would leave three sessions (2023 to 2025) and only two backtest folds. It would also lose 2020 and 2021, the last sessions with one party in control of the governorship and both chambers, which is the closest analog to 2027 (D-05, D-07).

LegiScan publishes a dataset for every Virginia session, licensed CC BY 4.0. Each dataset is a ZIP of JSON files, one per bill, person and roll call. Its bill histories repeat the LIS History wording. So 2016 to 2022 come from LegiScan, including 2021 Special Session I (where the 2021 session finished) and 2022 Special Session I (which holds 47 bills continued from 2022). LegiScan is also the source of member party for every session, because LIS has no party column (D-25).

Mixing two sources for one history is safe only if they would give the same answers. The **overlap check** (D-28) tests that on the two sessions both sources cover, 2023 and 2024. Each copy runs through the same code, from bronze to labels, and the results are compared bill by bill. The pass criteria were fixed in advance, before anyone looked at the data, so they cannot be tuned to pass:

1. the in-scope HB/SB sets match, with every difference explained;
2. `enacted` agrees on at least 99.5% of bills;
3. the terminal class agrees on at least 99%;
4. milestone dates agree on at least 98% of (bill, milestone) pairs;
5. the passed-both-chambers and enacted rates are within 0.5 points.

No model trains on a LegiScan session until the check passes. The 2023 and 2024 LegiScan datasets are used only for that check and never become training input.

**Running it.** `uv run python -m ingest.overlap_check` builds a second warehouse, `data/warehouse/overlap/overlap.duckdb`, in which 2023 and 2024 come from LegiScan (`sql/macros/source_selection.sql`). It compares that build with the training warehouse and writes `reports/overlap_2023_2024.md`: one table per criterion, every disagreement with its cause, and the feature-parity check of D-29. `--no-build` reuses the last overlap build. It exits 0 when every criterion passes.

**Result (2026-12-20, D-47).** All five criteria pass in both sessions. The one disagreement is 2024 SB498, whose LegiScan history lacks the final chapter row. All 34 features agree on every (bill, day) row. The gate is open: the spine and features cover 2016-2027.

## Contracts and the validation gate

A contract (`contracts/<era>/<File>.yaml`) is a written promise about a file. It lists the columns (matched regardless of order and case), which may be blank, the accepted values of flag columns, the primary key, row-count bounds and the date format. Each contract was generated from the real files by `scripts/gen_contracts.py`, reviewed, and then frozen. Changing one takes a dated entry in `docs/DECISIONS.md`.

A file that breaks its contract raises `SchemaContractError`. The error carries a readable diff: missing, unexpected and renamed columns, the first duplicate keys, null-rate and row-count violations. The run exits with 2, so the pipeline stops loudly instead of quietly publishing wrong forecasts (invariant 9). The gate is physical: a file reaches `data/raw/validated/` only through `validate.py`, and the bronze writer reads only from there.

The parser is strict on purpose. It makes only the quote repairs for defects Phase 0 documented (the `Sponsors` patron-type quoting, logged with a count), and any other malformed line fails.
