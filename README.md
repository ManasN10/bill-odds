# Bill Odds

Bill Odds gives every House Bill and Senate Bill in Virginia's 2027 General Assembly session a calibrated probability of becoming law. It explains each forecast in plain English and grades its own accuracy in public. I built it for people who follow the legislature: advocates, reporters, legislative staff, students and residents.

Every bill gets the same method, with neutral wording and no party colors. Each forecast says why it is what it is: the factors pushing it up or down, in points. Accuracy is reported against simple baselines, including where the model is weak.

## Status (December 24, 2026)

| Part | State |
|---|---|
| Forecasts for every 2027 HB and SB | Built. A preview runs on prefiled bills; the frozen v1.0 model goes live before session day 1 (January 13, 2027). |
| Hourly pipeline (GitHub Actions) | Built. It is being rehearsed by hand before go-live. |
| Public audit log of every published forecast | Built: hash-chained and signed. It starts with the first live publish. |
| `/status` page | Built. It shows the run behind the current deployment and says what has not been measured yet. |
| Email alerts (follow a bill, daily digest) | Built and tested, **not live**. Sending stays off until the sending domain is set up. |
| Usage statistics and the A/B test | Built and tested, **not live**: no analytics key is set. |
| AI-written bill summaries | **Not built.** |

## How it works

```mermaid
flowchart LR
  LIS["Virginia LIS data files<br/>(2023 onward)"] --> RAW["Raw archive<br/>(private bucket)"]
  LS["LegiScan datasets<br/>(2016-2022 history)"] --> RAW
  RAW --> BRONZE["Bronze Parquet<br/>(typed, one table per file)"]
  BRONZE --> WH["DuckDB warehouse (dbt)<br/>staging → dims and facts →<br/>daily spine and features → labels and marts"]
  WH --> MODEL["Staged model<br/>4 stage models, blended<br/>logistic regression + LightGBM"]
  MODEL --> AUDIT["Audit log<br/>(hash-chained, signed)"]
  MODEL --> SITE["Static JSON → Next.js site<br/>(Vercel)"]
  SITE --> MAIL["Daily digest email<br/>(built, off)"]
```

1. **Ingest.** The pipeline fetches the state's Legislative Information System (LIS) CSV files politely: conditional GETs, at most one request a second, and a descriptive User-Agent. Raw files go to a private archive, because the LIS terms do not allow redistributing them. Only derived data is published.
2. **Warehouse.** A dbt project on DuckDB (`sql/`) turns the files into bills, events and milestones, a daily spine of every open bill, the features, and the outcome labels. Every feature is computed "as of" a day, using only what was known by the end of that day. Each feature is registered with its as-of rule in `model/feature_registry.yaml`, and leakage tests replay history to check it (`tests/test_leakage.py`).
3. **Model.** A bill's path is four milestones: clears its first committee, passes its chamber, passes both chambers, becomes law. The chance of becoming law is the product of the chances of the milestones still ahead, each estimated by its own model, so the forecast moves as the bill does. Each stage model blends a logistic regression and a LightGBM model. The choice was made on 2019-2025 backtests only (`model/selected_config.json`, `reports/backtest/model_selection.md`). The derivation is in [`docs/MODEL_CARD.md`](docs/MODEL_CARD.md).
4. **Explanations.** Each stage model's log-odds is split into exact Shapley values: TreeSHAP for LightGBM, coefficient × (value − mean) for logistic regression. These are grouped into 12 plain-English groups; a group's push in points is how much the bill's chance of becoming law changes when that group's Shapley values are removed, and the page shows the largest ones (`model/explain.py`, `model/explanations.yaml`).
5. **Publishing.** Each run writes the site's JSON, validated against shared schemas (`contracts/web/`, checked in Python and TypeScript). It also appends the forecasts to a hash-chained audit log, which is never edited (`pipeline/audit.py`), and deploys a static Next.js site. A schema, freshness or sanity failure stops publishing, and the last good forecasts stay up with a visible "stale" notice.

## Results

### One-time test on the 2026 session
The model was trained on 2016-2025 and tested once on 2026, which no model, baseline or tuning step had read (`reports/test_2026/summary.md`; two data rules prompted by 2026 cases are disclosed in `docs/MODEL_CARD.md` §2.1). It is compared with B3, the best of three simple baselines. B3 is the historical rate of becoming law for bills at the same stage, with the same patron majority and governor-party match, under the same kind of government.

| Checkpoint | Bills | Brier, model / B3 | Model − B3 (95% interval) | AUC, model / B3 |
|---|---:|---|---|---|
| At filing | 2,362 | 0.2167 / 0.2342 | −0.0175 [−0.0220, −0.0135] | 0.701 / 0.621 |
| Day before session | 1,533 | 0.2178 / 0.2333 | −0.0156 [−0.0205, −0.0106] | 0.692 / 0.616 |
| Day before crossover | 1,807 | 0.1136 / 0.1315 | −0.0179 [−0.0243, −0.0119] | 0.868 / 0.834 |
| Day before adjournment | 1,170 | 0.0415 / 0.0467 | −0.0052 [−0.0066, −0.0037] | 0.845 / 0.697 |

It beat B3 at all four checkpoints: both paired differences (Brier score and log loss) had 95% intervals below zero, over 1,000 resamples of companion-bill clusters.

**Where it is miscalibrated.** Late in the session, its high forecasts are too confident. Bills it put at 80-90% became law less often than that (same report, calibration tables):
- the day before crossover, 584 bills averaged an 86.2% forecast and 77.7% became law;
- the day before adjournment, 84 bills averaged 87.8% and 70.2% became law.

At filing, the 30-40% bin was also too high (244 bills, 35.7% forecast, 27.5% observed). The 2027 success criteria check calibration at each checkpoint separately (D-61), and the 2026 test would have failed that criterion at all four. I publish this as it is.

This result belongs to the configuration from before a label fix (D-57). The fix changed 150 of 1,019,122 training rows, and the test was not rerun (`docs/MODEL_CARD.md`).

### Backtests, 2019-2025
Rolling-origin folds: each session is predicted from the sessions before it. The results are in `reports/backtest/summary.md`. They are somewhat optimistic, because the configuration was chosen on these same folds; the 2026 test is the unbiased estimate.

## Pipeline, measured

One full rebuild of the warehouse from the bronze files (`uv run python -m ingest.build_warehouse`), measured on 2026-12-24 on an Apple-silicon MacBook (time from `/usr/bin/time -l`). The commands and their output are in [`reports/pipeline_measured.md`](reports/pipeline_measured.md).

| Measure | Value |
|---|---|
| Full rebuild (12 sessions, 2016-2027), wall clock | 71.9 s |
| Peak memory (maximum resident set size) | 3.05 GB |
| dbt nodes run | 66, all passing: 5 seeds, 30 tables, 1 view, 25 data tests, 5 unit tests |
| Raw files in the archive | 414 files, 467 MB (`data/raw`, private) |
| Bronze Parquet | 24 tables, 164 files, 5,465,098 rows, 31 MB |
| Warehouse rows: staging (10 tables) | 5,623,065 |
| Warehouse rows: dimensions and facts (6 + 6 tables) | 39,344 and 920,753 |
| Warehouse rows: daily spine and features (1 + 1 table) | 1,160,071 each |
| Warehouse rows: labels and marts (3 + 3 tables) | 112,322 and 2,039 |
| Warehouse file | 266 MB |

The warehouse is rebuilt in full every run instead of incrementally. At about 70 seconds a rebuild is cheap, and a full refresh means the same inputs always give the same tables: `tests/test_build_warehouse.py::test_warehouse_builds_identically_twice` hashes every table and view of two builds and requires them to match. The DuckDB file itself is not byte-identical, because its internal layout varies.

## Tests

| Suite | Count | Command |
|---|---:|---|
| Python, fast | 598 | `uv run pytest -q -m "not slow and not network"` |
| Python, slow (leakage replays, backtest and frozen-model checks) | 42 | `uv run pytest -q -m slow` |
| Python, network (one live request to an LIS file) | 1 | `uv run pytest -q -m network` |
| dbt data and unit tests | 30 | run inside `uv run python -m ingest.build_warehouse` |
| Website unit tests (vitest) | 181 | `cd web && npm test` |
| End-to-end (Playwright, phone and desktop) | 154 | `cd web && npm run build && npm run test:e2e` |

Counts are from 2026-12-24 (`reports/pipeline_measured.md`). Of the 154 end-to-end tests, 9 skip in a normal build: 8 are the experiment's tests, which need a build with it switched on, and 1 is the link check, which runs on desktop only.

## Limitations
- **History is thin for some features.** A feature is used only if it can be computed the same way in every training session, from LegiScan and both LIS formats. Hearing schedules, fiscal impact statements, seniority, committee roles and bill text are therefore not used (`docs/MODEL_CARD.md`, D-29).
- **2016-2022 come from LegiScan.** Labels for the 2019-2022 backtest folds come from that source. An overlap check on 2023-2024 found the two sources agree on enactment for 100% and 99.96% of bills (`reports/overlap_2023_2024.md`).
- **Unified government.** 2027 has one party holding the governorship and both chambers. The governor stage learns that situation mostly from 2020-2021.
- **Overconfidence late in the session** (above).
- **Same-day actions** come from the hourly bill file until the nightly history file catches up. A forecast made from the hourly file is labelled as such on the site.
- **Not a statement about merit.** A forecast estimates whether a bill becomes law, not whether it should.

## Data sources and licenses
- **Virginia Legislative Information System data files:** https://lis.virginia.gov/data-files. The raw CSV files are never committed or published; the site publishes derived data with attribution.
- **LegiScan** datasets for 2016-2022 history, under CC BY 4.0: https://legiscan.com.
- **The forecasts and derived fields** on the download page are published under CC BY 4.0 (D-59).
- **Fonts:** Inter and JetBrains Mono (SIL Open Font License), served from the site itself.
- **Code license:** not chosen yet.

## How to run it
Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/), and Node 24.

```sh
uv sync
uv run python -m ingest.run --sessions 20271          # fetch the 2027 LIS files (polite: 1 request/s)
uv run python -m ingest.build_warehouse               # build the DuckDB warehouse (about 70 s)
uv run python -m model.score_live --model baseline2 --dry-run   # the simple baseline, into data/_local/
uv run python -m model.publish                        # write the site's JSON from that run
cd web && npm ci && npm run build && npx next start -p 3100
```

This builds the site from Baseline 2 (a rate table by stage), which needs no trained model. The staged model's local dry run is `uv run python -m model.score_live --model candidate --dry-run`; it imports LightGBM, which on a Mac needs the OpenMP library on its load path. The published forecasts come only from the frozen model, in CI.

The history sessions come from the private archive (`uv run python -m ingest.archive_sync pull`, which needs bucket credentials), or can be rebuilt with `uv run python -m ingest.run --backfill`. Decisions and their reasons are in [`docs/DECISIONS.md`](docs/DECISIONS.md), and every column is described in [`docs/DATA_DICTIONARY.md`](docs/DATA_DICTIONARY.md).

## How AI and ML are used
- **Machine learning** produces the forecasts: four stage models (logistic regression blended with LightGBM gradient-boosted trees), trained on 2016-2026 sessions for v1.0 (2016-2025 for the 2026 test) and evaluated by session, never on a random split. The explanations come from Shapley values of those same models. No language model is involved in a forecast or its explanation: the sentences are fixed templates filled with the bill's own facts (`model/explanations.yaml`).
- **Generative AI is not used on the site.** If AI-written bill summaries are added later, each will be labelled as AI-generated on the page.
- **Statistics for the A/B test** (built, not running) use a Bayesian Beta-Binomial comparison, fixed in advance in [`docs/EXPERIMENT_PLAN.md`](docs/EXPERIMENT_PLAN.md).
