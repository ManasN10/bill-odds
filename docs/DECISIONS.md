# Decision log

Each decision has an ID that code comments and prompts can cite. **Owner** means the owner must approve or choose before the phase that depends on it; until then the default applies. When a decision changes, keep the old text, add the date and the reason, and update the affected config.

## Open questions for the owner (answer before Phase 1)
*All answered as of 2026-12-17.*
1. ~~**Contact identity.** Which email goes in the crawler User-Agent and on the site? Will the site name you publicly?~~ **Answered 2026-12-17:** egv7pq@virginia.edu, in the User-Agent and on the site; the site names the owner as Manas Niranjan (D-16, D-26).
2. ~~**Domain.** Buy a domain (about $10–15 a year)? It is needed for email deliverability (SPF, DKIM, DMARC) and makes the site look credible. See D-16.~~ **Answered 2026-12-17:** `manasniranjan.dev`; the site is `billodds.manasniranjan.dev` (D-16).
3. ~~**Raw archive.** Use Cloudflare R2 (free tier) or a private GitHub repo? See D-04.~~ **Answered 2026-12-17: Cloudflare R2** (D-04).
4. ~~**Labels.** Approve D-01: incorporated bills count as "not enacted" on the headline forecast, with a separate "policy enacted" view.~~ **Answered 2026-12-17: approved** (D-01).
5. ~~**Regime handling.** Approve D-07, which replaces the fixed 5x weight on 2026.~~ **Answered 2026-12-17: approved** (D-07).
6. ~~**dbt.** Plain SQL files or dbt? See D-11.~~ **Answered 2026-12-17: dbt-duckdb** (D-11).
7. ~~**Historical range.** LIS has no files before 2023 (see D-05). Register a free LegiScan API key for a 2016-2022 backfill (Option B), or train on 2023-2025 only (Option A)?~~ **Answered 2026-12-17: Option B** (D-05, D-28).
8. ~~**Member party source.** LIS files carry no party codes (D-25). Use LegiScan people records or a hand-built member seed? *Narrowed 2026-12-17:* under D-05 Option B, 2016-2022 party can only come from LegiScan, because no LIS member file exists for those years. The question left is whether 2023-2027 also use LegiScan (proposed, one method for every session) or a hand-built seed.~~ **Answered 2026-12-17: LegiScan for every session, 2016-2027** (D-25).
9. ~~**Odd-year carryovers.** Approve D-24: carryovers that died at the fall deadline are shown as resolved and excluded from training rows.~~ **Answered 2026-12-17: approved** (D-24).

---

### D-01 Forecast target and outcome labels — decided by owner 2026-12-17 (approved as proposed)
- **Headline question:** "Will this bill number become law?" `enacted = 1` when the bill receives a chapter number. That covers a governor's signature, becoming law without a signature, a veto override, and governor amendments that were accepted.
- **Terminal classes:** `enacted`, `failed` (killed or PBI'd, left in committee at a deadline, stricken, defeated on the floor, veto sustained), `incorporated` (with `incorporated_into`), and `continued` (even years only).
- **Primary metric target:** `incorporated` counts as 0. The UI labels such bills "Incorporated into HB n" and links to the surviving bill, and the page explains that the content may still become law.
- **Secondary target `policy_enacted`:** enacted, or incorporated into (or identical to) a bill that was enacted. It is reported on the scorecard next to the primary target.
- **Why not drop incorporated bills from scoring, as the first draft proposed:** a bill is known to be incorporated only after the fact. Removing bills from the scoring denominator because of how they ended is selection on the outcome, and it would make the scorecard look better than the forecasts were. The "excluding incorporated" view is still published, labeled as a sensitivity analysis.
- **Owner decision (2026-12-17): approved as written.** D-27 and D-31 set out how the labels are derived.
- **Owner decision (2026-12-21, D-53): two refinements of `policy_enacted`.**
  - **Unresolved survivor.** It is NULL while the survivor of an incorporation is unresolved (open), not 0. A live 0 that later became 1 would change a published grade.
  - **Incorporation only, for now.** It counts incorporation into an enacted bill, not identical bills. Identity between bills is not yet derived.
  - **Status.** Built in Phase 3 (2026-12-21): `label_bill_outcome.policy_enacted` is NULL while the bill or its survivor is open, a build assertion checks exactly that, and the unit test expects it. No closed session changed (D-53).

### D-02 Scope — owner, proposed
HB and SB only. Excluded: resolutions (HJ, HR, SJ, SR), because most are commendations that always pass, and budget bills, detected by the title "Budget Bill" plus `config/excluded_bills.yaml`. Carryovers from 2026 are included and flagged; the scorecard reports them separately as well as in the total. Excluded bills stay in the warehouse with an `excluded_reason`: we filter, we don't delete.

### D-03 Hosting and deployment — decided
- **Hosting:** Vercel Hobby, which is for personal, non-commercial use only, so the site must not run ads or sell anything.
- **Deploys:** GitHub Actions builds and deploys with the Vercel CLI (`vercel build --prod`, then `vercel deploy --prebuilt --prod`). Vercel's automatic deploys of `main` are turned off in `vercel.json`; pull-request previews stay on.
- **Data:** generated forecast JSON is not committed to git. Committing about 3,000 changing JSON files every hour would bloat the repo by gigabytes over a session.
- **Why not Vercel cron:** on Hobby it runs at most once a day, so the hourly schedule lives in GitHub Actions.

### D-04 Raw LIS archive — decided by owner 2026-12-17: Cloudflare R2
The LIS terms allow keeping copies for research but not redistributing the original CSV files, so the raw archive must be private. Default: a private Cloudflare R2 bucket (S3-compatible, free tier). Alternative: a private GitHub repo. Derived tables (rates, features, forecasts) may be public.

**Owner decision (2026-12-17): Cloudflare R2.**
- **Contents.** One private bucket holds the raw LIS archive and the LegiScan datasets (D-28), with the same key layout as `data/raw/` and its `_manifest.jsonl`.
- **No public access.** The bucket has no `r2.dev` public URL and no custom domain.
- **Write-once.** File names carry the fetch time and hash, so nothing is ever overwritten. No lifecycle rule deletes or expires objects.
- **Credentials.** An R2 API token limited to this bucket, with object read and write only. It comes from environment variables locally and GitHub secrets in CI (invariant 8): `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`. Access goes through R2's S3-compatible API.
- **Size.** The free tier includes 10 GB of storage. Each run logs the archive size, and a GitHub issue opens at 8 GB.
- **Setup.** The owner creates the bucket and the token from steps that Phase 1 writes out. Until then, the hourly archive writes to the gitignored `data/raw/` on the owner's Mac (D-23), and Phase 1 uploads it once the bucket exists.
- `config/site.yaml` records the provider; the bucket name and credentials stay out of the repo.

### D-05 Historical range — decided by owner 2026-12-17: Option B (set up in Phase 0, 2026-12-14)
Use the earliest session whose files are complete and consistent, targeting 2016 or earlier. LegiScan (CC BY 4.0) is the fallback for any session where legacy LIS files are missing. Phase 0 records the choice here.

**Phase 0 finding (docs/RECON.md, Availability):** LIS CSV files exist only for 2022 (a fragment), 2023, 2024, 2025, 2026 and 2027. Every session from 1994 to 2021 returns 404 on both the legacy host and the blob, and the Internet Archive holds no older copies. The legacy "221" folder holds 2022 Special Session I, not the 2022 regular session.
- **Option A, LIS only (the default until the owner decides):** training sessions 2023, 2024 (legacy copy) and 2025; backtest folds 2024 and 2025; one-time test 2026; production trained through 2026. Two folds are thin for choosing a model, and there is no 2020-2021 unified-government analog for D-07.
- **Option B, LIS plus LegiScan for 2016-2022 (recommended):** restores the 2019-2025 folds and the 2020-2021 analog. Requires a free LegiScan API key, a second ingestion path, mapping LegiScan action text onto `sql/seeds/action_patterns.csv`, and an overlap check on 2023-2024 showing that both sources give the same labels.
- `config/splits.yaml` is unchanged until the owner chooses; under A, `first_training_session` becomes 2023 and `backtest_folds` becomes [2024, 2025].

**Owner decision (2026-12-17): Option B.** The owner has registered a LegiScan API key; it is read from `LEGISCAN_API_KEY`.

| Sessions | Source | Role |
|---|---|---|
| 2016-2022, including 2021 Special Session I (`20212`) and 2022 Special Session I (`20222`) | LegiScan datasets | training history |
| 2023 and 2024 | LegiScan datasets | overlap check only (D-28); never training input |
| 2023 | LIS legacy `231` (the only copy) | training |
| 2024 | LIS legacy `241` (D-21) | training |
| 2025, 2026, 2027 | LIS blob | training (2025), the one-time test (2026), live (2027) |

- **Splits.** `config/splits.yaml` keeps `first_training_session: 2016` and `backtest_folds: [2019, …, 2025]`; D-06 and D-07 stand as written. The 2020-2021 unified-government analog is restored.
- **Gate.** No model is trained on LegiScan sessions until the 2023-2024 overlap check in D-28 passes. If it fails and the cause can't be fixed in the mapping, stop and ask the owner; Option A is the fallback.
- **2022 Special Session I comes from LegiScan,** not LIS legacy `221`, so all of a 2022 bill's history comes from one source. The `221` copy becomes a cross-check for the 47 continued bills (D-27 point 4).
- How LegiScan is ingested, mapped and checked: D-28. Feature rules across sources: D-29.

### D-06 Validation design and the one-time 2026 test — decided
- **Backtest:** rolling origin. For each fold year 2019–2025, train on all earlier sessions and predict that year. These folds choose the model, hyperparameters, recency half-life and calibrator.
- **Test:** 2026 is scored once, after selection is frozen, by `model/evaluate.py --run-test`. The script sets `test_run_logged: true` in `config/splits.yaml` and appends the results here.
- **Production:** the production model is retrained through 2026 and frozen as v1.0.0 before Jan 13.
- **What has been seen of 2026 (disclosed by the owner, 2026-12-22).** Aggregate 2026 outcomes (bills passed, enacted and vetoed) were seen in the Phase 0 data checks and are quoted in D-08 and `docs/RECON.md`. A copy in comments in `config/political_context.yaml` was deleted on 2026-12-22. No model, baseline or tuning step has read 2026: `model/splits.py` refuses it outside the one-time test (D-54). From now until the test is logged, no modeling choice may cite 2026 outcomes.
- **How the test will be judged (written 2026-12-22, before the test command was built or run; no 2026 outcome read).**
  - **Model under test:** the configuration in `model/selected_config.json` as committed (D-55: the blend at every stage, no calibrator, clipped to [0.005, 0.995]). It is trained on 2016-2025 and scores every open 2026 bill. The run records the commit it used.
  - **Primary comparison:** at each of the four checkpoints (at filing, launch, crossover eve, adjournment eve), the staged model against B3 on Brier score and log loss. Each difference (staged - B3) gets a paired 95% interval from 1,000 bootstrap resamples of companion clusters (D-42), the same method as the backtest. At a checkpoint, the model **beats B3** if both intervals are below 0, **loses to B3** if both are above 0, and otherwise shows **no clear difference**. All four checkpoints are reported, whatever they show.
  - **Also reported:**
    - B1 and B2, and Brier skill against each baseline;
    - AUC;
    - calibration: expected calibration error with its interval, and reliability bins with Wilson intervals;
    - results by party: calibration-in-the-large (mean forecast minus observed rate) by patron party and by majority status at every checkpoint, next to B3's, with gaps over 5 points flagged;
    - the secondary targets.
    2026 is a unified-government session like 2020, where the backtest lost to B3 at three checkpoints, so the party results are read with that in mind.
  - **Nothing will be retuned, whatever the result.** No choice of model, feature, hyperparameter, half-life, calibrator or blend will be changed because of 2026. Production v1.0 is retrained through 2026 with the same configuration (D-06 above). If the result disappoints, what was learned is written here. Any change afterwards is a new, labeled configuration, evaluated on the 2019-2025 backtests only and scored separately (invariant 4).
- **How the command guards the test** (`model/evaluate.py`, built 2026-12-22, not yet run on 2026):
  - `--run-test` refuses, before reading anything from 2026, unless all of these hold:
    - `--confirm-one-time-test` is passed and `test_run_logged` is false;
    - the D-06 log below is still unfilled;
    - the git tree is clean and `model/selected_config.json` is committed as it stands, with no calibrator other than `none`;
    - a rehearsal on a clean tree at the same commit reproduced the 2025 fold byte for byte, with the same package versions and the same 2016-2025 data as the committed backtest (data fingerprint).
  - **Attempt record:** `reports/test_2026/attempt.json`, with a copy in `~/.local/state/bill-odds/`, is written before the first query. From then on it says `test_session_read: true`, so a run that stops partway counts as having read 2026. It sets `results_written: true` before any result is written.
  - **Reruns:** an attempt that reached that point cannot be rerun. An earlier attempt that stopped before it can be rerun only with `--after-crash`, after the record is committed and disclosed here, and only with the first attempt's configuration.
  - **On success:** the command appends the result below, then sets `test_run_logged: true`.
  - **Rehearsal:** `--rehearse` runs the same functions with 2025 as the test year, trained on 2016-2024 and refitted from scratch. It writes only to `data/_local/test_rehearsal/`, never sets the flag or writes here, and must reproduce the committed `reports/backtest/2025/metrics.json` byte for byte.
- **Test run log:**
  - 2026-12-22T16:04:11Z · commit `ba19d8d034b837f75d93227ae2ece35ff0514778` · trained 2016-2025, scored 2026 (`reports/test_2026/summary.md`).
  - at_filing: beats B3. Brier 0.2167 vs 0.2342, difference [-0.0220, -0.0135]; log loss 0.6213 vs 0.6610, difference [-0.0497, -0.0304].
  - launch: beats B3. Brier 0.2178 vs 0.2333, difference [-0.0205, -0.0106]; log loss 0.6239 vs 0.6592, difference [-0.0464, -0.0238].
  - crossover_eve: beats B3. Brier 0.1136 vs 0.1315, difference [-0.0243, -0.0119]; log loss 0.3632 vs 0.4089, difference [-0.0632, -0.0278].
  - adjournment_eve: beats B3. Brier 0.0415 vs 0.0467, difference [-0.0066, -0.0037]; log loss 0.1594 vs 0.1973, difference [-0.0513, -0.0259].

### D-07 Political regime handling — decided by owner 2026-12-17 (approved as proposed)
- **Replaces** the first draft's fixed 5x weight on 2026 for the governor stage.
- **Regime features:** `unified_government`, `patron_matches_governor_party`, `patron_is_majority`, and interactions such as `party_line_final_vote × unified_government`.
- **Recency:** exponential recency weights whose half-life is tuned on the backtest folds.
- **Why:** 2026 is not the first unified session. 2020–2021 (Northam with a Democratic House and Senate) are the closest analog to 2027. A tuned half-life is defensible in an interview; "5x" is not.
- **Override:** the owner can still require extra weight on 2026; if so, record the number and the reason here.
- **Owner decision (2026-12-17): approved as written.** No override was requested, so 2026 gets no extra weight beyond the tuned recency half-life.

### D-08 Governor-stage model — decided, revisit after the backtest
Vetoes are rare under unified government: 4 in 2020, none in 2021 Special Session I, 31 in 2026 out of about 1,156 bills. So the governor stage defaults to an L2-regularized logistic regression with regime interactions. LightGBM must beat it on backtest log loss to replace it.
- **Amended by the owner (2026-12-22).** The 2026 figure above was seen in the Phase 0 checks (D-06 discloses it); it is not a basis for the choice. The governor model is chosen on the 2019-2025 backtest folds only, and no modeling choice may cite 2026 outcomes until the test is logged.
- **Amended again by the owner (2026-12-22), after seeing the backtest and before the 2026 test.** P4 follows the same rule as P1-P3: the blend of the logistic and LightGBM models is used when it beats both on mean 2019-2025 stage log loss. The rule above (LightGBM alone must beat logistic) no longer applies. On the folds the blend wins (0.1767 vs 0.1814 logistic, 0.1831 LightGBM), so P4 is the blend (D-55). The owner made this choice knowing the backtest result, so it adds to the selection optimism D-55 records; the 2026 test remains the unbiased estimate.

### D-09 Snapshots and provenance — decided
- **What a snapshot is:** each pipeline run that changes forecasts writes one compact CSV snapshot to the `audit-log` branch, gzipped and about 40 KB.
- **Hash chain:** each snapshot's manifest records its own SHA-256 and the previous manifest's hash.
- **Attestation:** `actions/attest-build-provenance` signs the manifest. In a public repository the signature is recorded in Sigstore's public transparency log, which gives a timestamp a third party can verify.
- **Branch protection:** `audit-log` blocks force pushes and deletions.
- **Why not plain git history:** git commit dates can be set to anything, so git history alone does not prove when a forecast was made.

### D-10 Scorecard rules — decided; frozen in `docs/PREREGISTRATION.md` before day 1
- **Checkpoints:** each bill's first forecast (`at_filing`), launch, crossover eve, adjournment eve.
- **Population:** only bills still open at the checkpoint, scored on the primary target. Secondary views: `policy_enacted`, excluding incorporated bills, carryovers only.
- **Metrics:** Brier score with the Murphy decomposition, Brier skill score against Baseline 3, log loss, AUC, ECE, and a reliability diagram with Wilson intervals. Confidence intervals come from a bootstrap that resamples companion clusters.
- **Interim scorecard at crossover:** stage forecasts that have resolved by then (clears first committee, passes origin chamber), so early deaths don't bias it.
- **Final scorecard:** after the last governor actions, about 30 days after the reconvened session.

### D-11 SQL organization — decided by owner 2026-12-17: dbt-duckdb
Default: plain SQL files in `sql/` run by a small Python runner, with assertion files in `sql/tests/`. Alternative: dbt-duckdb, which adds built-in tests, documentation and a lineage graph, and shows up often in analyst job posts, at the cost of more setup. Either is fine; choose before Phase 2.

**Owner decision (2026-12-17): dbt-duckdb.**
- **Project.** The dbt project lives in `sql/` (`sql/dbt_project.yml`), so the paths already planned stay where they are. Models go under `sql/models/` in folders for staging, core (dimensions and facts), labels, marts, spine and features. The reviewed mappings stay in `sql/seeds/` as dbt seeds. The assertion files in `sql/tests/` become dbt singular tests, which work the same way: SQL that returns the failing rows.
- **Build order** comes from `ref()` dependencies, not from file-number prefixes.
- **Commands stay the same.** `uv run python -m ingest.build_warehouse` becomes a thin wrapper around `dbt build` (seeds, models, tests), and `--tests-only` wraps `dbt test`. The wrapper still logs row counts per model and fails if any test fails, so CI and the documented commands do not change.
- **Settings.** Bronze Parquet is declared as dbt sources. The profile is committed with the project, points at `data/warehouse/bill_odds.duckdb` and holds no secrets. dbt's anonymous usage statistics are turned off.
- **Versions.** Phase 2 adds `dbt-core` and `dbt-duckdb` to `pyproject.toml`, pinned.
- **Determinism.** dbt can run models in parallel, so every model that writes rows orders them with a total order. The Phase 2 test that the warehouse builds identically twice still applies.

### D-12 Chart library — decided
Observable Plot, through one `<PlotFigure>` client wrapper. It handles editorial charts such as reliability diagrams, bands and annotations with little code. Use only one chart library.

### D-13 AI summaries: inputs and model — owner, after the bake-off
- **Inputs:** the official LIS summary for each version, plus the title and the Code sections changed. Full text is fetched only when a summary is missing or a version diff needs it.
- **Model choice:** summarize the same 50 bills with Haiku 5.5, Sonnet 5.5 and Opus 5.5, then pick the cheapest model that meets the error bar in the QA rubric.
- **How:** Batch API with structured outputs.

### D-14 A/B experiment — owner (the question)
- **Default test:** where the "Why the model thinks this" card sits. Control: collapsed below the stage funnel. Treatment: expanded above the fold. The explanation never disappears for either group.
- **Primary metric:** follow-form submissions per exposed visitor.
- **Analysis:** Bayesian, with the decision rule pre-registered in `docs/EXPERIMENT_PLAN.md`.
- **Power:** at realistic traffic (about 500 visitors per arm), the smallest lift the test can reliably detect is roughly 5% → 9.6%.

### D-15 Email — owner (budget)
- **Flow:** double opt-in, with a daily digest as the default.
- **One-click unsubscribe:** RFC 8058 (a `List-Unsubscribe` header plus `List-Unsubscribe-Post`).
- **Budget:** Resend's free tier caps sending at 100 emails a day, confirmations included. Plan to move to Pro ($20 a month) when daily sends approach about 90.

### D-16 Domain and identity — decided by owner 2026-12-17
Owner chooses the domain and the public contact. Until then the site uses the `*.vercel.app` URL and email sending stays off.

**Owner decision (2026-12-17):**
- **Domain.** `manasniranjan.dev`, registered at Name.com. The first year is free through the GitHub Student Developer Pack, and renewal after that is paid. The first renewal falls after the 2027 final scorecard; the owner decides then whether to renew.
- **Site.** https://billodds.manasniranjan.dev: a CNAME record at Name.com points to Vercel, where it is the production domain. `.dev` is on the HSTS preload list, so the site works only over HTTPS; Vercel issues the certificate. The `*.vercel.app` URL stays as a fallback.
- **Identity.** The site names its owner as Manas Niranjan. The public contact is egv7pq@virginia.edu, shown on the site and sent in the crawler User-Agent (D-26).
- **One place for these values.** All of them live in `config/site.yaml`, so a change (for example a new email address after graduation) is made there and nowhere else.
- **Email.** Sending stays off until Resend has verified the sending domain `billodds.manasniranjan.dev` through SPF, DKIM and DMARC records at Name.com (Phase 5). The sender address is chosen in Phase 5. The contact address above is for people, not for sending.

### D-17 Calendar updates and data corrections — decided
- **Calendar:** replacing estimated dates with official ones (on Jan 13, after the procedural resolution) is a data correction. It is logged here with a timestamp, and the model version does not change.
- **Bug fixes:** fixing a data-pipeline bug that does not touch the model is allowed. Corrected forecasts are published going forward; published snapshots are never rewritten, and an incident note goes on `/methodology`.

### D-18 Model versioning after the freeze — decided
Any change to features, training data, hyperparameters or calibration creates a new version (v1.1.0, …). v1.0.0 keeps being scored to the end. A new version is scored only on forecasts made after its release, and the scorecard shows each version separately.

### D-19 Database — decided
Neon Postgres, through the Vercel Marketplace integration. Supabase's free tier pauses projects after about 7 days of low activity, which would break alerts between sessions. Neon's free tier scales to zero and wakes on the next query.

### D-20 Bill text source — decided
Official LIS summaries come from `Summaries.csv`. When full text is needed, it comes from LegiScan's API (CC BY 4.0; the free tier allows 10,000 queries a month, corrected from 30,000 on 2026-12-21 per legiscan.com/legiscan, D-53) with attribution. Bill text is not fetched through the LIS API, whose terms are personal use only.

### D-21 2024 data comes from the legacy host — decided (Phase 0)
2024 is served by both hosts. The blob copy is a migrated re-export: its History ends 2024-05-17 (the legacy copy runs to 2024-11-07), and its action wording is rewritten for 1,253 bills. Its Bills.csv `Passed` flag also disagrees with History on 112 bills, while the legacy copy agrees. Use legacylis `241` for 2024 and the blob for 2025 onward.

### D-22 Same-day event order is file order — decided (Phase 0)
History has no sequence number or time of day. In every file, each bill's rows are in non-decreasing date order. Regenerated copies keep the same order (all 443 carryover histories in 20271 match 20261 row for row), and within a day the order follows the process (report, then rereferral, then reading). `event_seq` is therefore the row's position within the bill in the source file. It is not comparable across hosts: 10 bills are ordered differently in the two 2024 copies, which is one more reason for D-21.

### D-23 Live events when History is stale — decided (Phase 0), built in Phase 1
Every blob HISTORY.CSV was last regenerated on or before 2026-07-30, and 20271 History contains no 2027 actions. Phase 1 therefore:
1. archives every hourly fetch of the blob files from now on (private bucket), so interim and prefiling changes are captured with fetch timestamps;
2. derives provisional events from changes in Bills.csv `Last_*_action`, `Last_*_action_date` and `Last_*_actid`, Vote.csv, Docket and Subdocket, dated by the action date (never later than the fetch time) and superseded by History rows when History catches up;
3. adds HISTORY.CSV Last-Modified to the freshness checks. Like every other freshness failure, a stale History **stops publishing** (invariant 9): the last good forecasts stay live with a visible "stale" notice and a GitHub issue opens. The provisional path does not exempt it.

Consequence: if LIS does not resume regenerating History when the session opens, forecasts freeze until it does. The provisional events from point 2 still feed the warehouse and the archive, so they are ready when publishing resumes. The freshness threshold for History during session is set in Phase 1.

### D-24 Odd-year carryovers are resolved before day 1 — decided by owner 2026-12-17 (proposed in Phase 0)
In each of the last three carryover rounds, every carried-over HB/SB was left in committee at the fall deadline: 156 of 156 into 2023, 370 of 370 into 2025, and 429 of 429 into 2027, all dated 2026-11-17. Counting resolutions, the 2027 figure is 443 of 443.

Two other 2026 counts are not carryovers, and the warehouse must not use them to define carryovers:
- 431 bills have `Carried_over = Y` in 20261 Bills.csv. Two of them, HB496 and SB328, were reconsidered and enacted, and their flag was never cleared.
- 434 bills have any "continued" event. This adds those two, HB994 and SB729 (also reversed and enacted), and HB30 (continued to the special session).

So `is_carryover` is defined as "present in the odd-year file with an introduction date before July 1 of the prior year". It is not defined by the flag.

Proposal:
- 2027 carryovers stay in the warehouse with `is_carryover` (invariant 3) and appear on the site as resolved ("Left in committee, Nov 17, 2026"), with no forecast.
- They are not scored, which the open-bills-only rule of D-10 already implies.
- They are excluded from odd-year training rows.
- Revisit only if a future carryover survives the fall deadline.

*Added 2026-12-17 (D-05 Option B):* the training rule also covers the LegiScan odd years 2017, 2019 and 2021. The 2016-2022 rounds were never checked, so Phase 2 counts how many carryovers into 2017, 2019 and 2021 survived the fall deadline. If any did, they stay as ordinary training rows, the number goes in `docs/RECON.md`, and this decision is revisited before Phase 3.

*Corrected 2026-12-20 (Phase 2, D-46):* **two carryovers did survive a fall deadline: 2019 SB208 and SB944.** Both were continued in 2018, reported from Senate Local Government on 2018-07-24 during the interim, and still alive on 2019 day 1; both were passed by indefinitely on 2019-01-29. The 2026-12-18 log line read their January deaths as fall-deadline deaths. Every other carryover into 2017, 2019, 2021, 2023, 2025 and 2027 was resolved before day 1. As this decision says, the two stay as ordinary training rows (the spine starts them on day 0, D-46), and the number is in `docs/RECON.md`. **Approved by the owner on 2026-12-20:** D-24 stands; the two stay as training rows and start on day 0 in the spine. **Confirmed again at the close of Phase 2 (owner, 2026-12-20):** the correction is approved, so D-24 needs no further answer before Phase 3.

### D-25 Member party is not in LIS — decided by owner 2026-12-17: LegiScan for every session (raised in Phase 0)
Members.csv has house, id and name only, in both eras, and no other LIS file carries party. Patron party, majority status and party-line votes need a member-party table keyed by `member_id` (the padded `H0173` form) for every training session. Options: LegiScan people records (party, CC BY 4.0) or a hand-built public seed from the House and Senate rosters (about 140 members a session).

*Added 2026-12-17 (D-05 Option B):* no LIS member file exists for 2016-2022, so party and member identity for those sessions must come from LegiScan people records. A second consequence: a member's seniority and prior pass rate need one person key that spans both sources. `dim_member` therefore keys people by LegiScan `people_id`, and LIS `member_id` (padded form) maps onto it through a crosswalk built from the 2023-2024 overlap (chamber, district and name, with every unmatched member listed). **Still owner:** whether 2023-2027 party also comes from LegiScan (proposed, so that every session uses one method) or from a hand-built seed. Until the owner answers, Phase 1 ingests LegiScan people for every session, and Phase 2 builds the crosswalk either way.

**Owner decision (2026-12-17): LegiScan people records give patron and member party for every session, 2016-2027, live 2027 included.** One source and one method for every session (invariant 7). Party is taken per session, from that session's dataset.

**Cross-check.** The owner asked to compare LegiScan with the Members.csv party codes. Members.csv has no party column in any session (legacy: `MBR_HOU`, `MBR_MBRNO`, `MBR_NAME`, `MBR_MBRID`; new: the first three), so that comparison cannot be made. These checks are the closest the data allows. Phase 2 runs them, and every mismatch goes in `docs/RECON.md` under "Party cross-check (D-25)":
1. **Identity against Members.csv** (2022-2027, wherever an LIS file exists): each LIS `member_id` maps to exactly one LegiScan person in the same session and chamber. List every unmatched member, every many-to-one match and every name that differs.
2. **Party totals against `config/political_context.yaml`:** for every session from 2016 to 2027, the majority party in each chamber from LegiScan equals the config's `house_majority` and `senate_majority`. For 2026 and 2027, the party seat counts equal the config's `house_seats` (64-36) and `senate_seats` (21-19). Count only members serving on day 1, and list mid-session replacements separately.
3. **Changes and gaps:** list every member whose LegiScan party differs between sessions, every party code other than D or R, and every patron of an in-scope bill who has no party.

**When a check fails.** A mismatch stops the warehouse build until it is explained. If LegiScan is wrong, the correction goes in a reviewed seed, `sql/seeds/member_party_overrides.csv`, with one row per correction and a public source for each (for example the House or Senate clerk's roster). RECON lists every correction. The seed corrects errors only; it is not a second party source.

*Revised by owner 2026-12-17:* **party is verified by a spot-check of 10 members against the official House and Senate rosters, replacing the three checks above.**
- **Sample.** `scripts/recon/party_spot_check_sample.py` draws it from the 2027 Members.csv: seed 20271, 6 House and 4 Senate members. The official party of all 10 was read on 2026-12-17 and recorded in `docs/RECON.md` ("Party spot-check against the official rosters"). Phase 2 fills in the LegiScan side.
- **If it fails.** A party mismatch that is not just a naming difference means all 140 members of 2027 are checked against the House member table and the Senate roster, both of which list party for every member. Corrections still go only through `sql/seeds/member_party_overrides.csv`, with a source.
- **Unchanged, because these are not party checks:**
  - the crosswalk still lists every unmatched or many-to-one member;
  - an in-scope 2027 patron with no party is still a sanity failure (D-28 note).
- **Also kept (owner, 2026-12-17):** one automatic build check, that LegiScan's majority party in each chamber equals `config/political_context.yaml` in every session from 2016 to 2027. The spot-check covers only 2027, and this check is the only test of LegiScan party for 2016-2026.

*Amended by owner 2026-12-19 (D-43):* **the override seed may fill gaps as well as correct errors**, each row with a cited public source. It is still not a second party source: a row exists only where LegiScan has no party (a member it never lists, the Speaker's `H0000` vote) or a wrong one. A build check fails on any row without a source or that matches nothing.

### D-26 Recon User-Agent contact — decided (Phase 0); contact set 2026-12-17
Phase 0 fetched with `BillOdds-Research/0.1 (+contact: placeholder-pending-owner)`. `scripts/recon/common.py` reads the `BILLODDS_CONTACT` environment variable so the real contact can be set without a code change.
*2026-12-17:* the contact is now egv7pq@virginia.edu (D-16). `scripts/recon/common.py` reads it from `config/site.yaml`, and `BILLODDS_CONTACT` still overrides it. Phase 1's client builds its User-Agent from the `crawler.user_agent` template in the same file: `BillOdds/{version} (+https://billodds.manasniranjan.dev; egv7pq@virginia.edu)`.

### D-27 A bill's outcome is its final state — decided (Phase 0), built in Phase 2
Terminal-looking actions are sometimes undone. In 2026, 21 HB/SB had a continuance, a kill or a floor defeat followed by later progress, and 16 of them were enacted. HB496 is an example: continued on Feb 6, reconsidered on Feb 13, then Chapter 623. The label code therefore:
1. takes each bill's outcome from its **last** terminal event, never its first;
2. treats "Reconsidered by …" (seed event `reconsidered`) as reopening the bill;
3. does not use Bills.csv `Carried_over` as a label or as the carryover definition (see D-24);
4. for a bill continued into a special session (`Continued to <year> Sp. Sess.`), takes the outcome from the special-session file under the same bill number. In scope this affects only 2022 (47 bills, needed only if LegiScan adds 2022); the 2026 case, HB30, is a budget bill. *2026-12-17: now needed, since D-05 Option B adds 2022. The special-session copy comes from LegiScan (D-05).*

Phase 2 adds a label test for each kind, using HB496, HB994, SB328 and SB729 as fixtures.

### D-28 LegiScan ingestion and the 2023-2024 overlap check — decided 2026-12-17 (follows D-05 Option B)
- **What is fetched.** Virginia's per-session LegiScan datasets, through the API's dataset list and dataset download calls. Phase 1 confirms the real layout and field names before it writes contracts; this decision names no field.
- **Query budget.** One list call plus one download per session: about 12 queries for the whole backfill, against a free tier of 10,000 a month (corrected from 30,000 on 2026-12-21 per legiscan.com/legiscan, D-53). A dataset is downloaded again only when its hash changes.
- **Key.** `LEGISCAN_API_KEY` comes from the environment. It never appears in the repo, in logs or in `_manifest.jsonl`; the key sits in the query string, so URLs are redacted before they are written anywhere. The hourly pipeline does not need the key: LegiScan sessions are closed, and CI rebuilds from the private archive.
- **Storage and credit.** Raw datasets go to the private archive next to the LIS files (D-04). CC BY 4.0 would allow redistribution, but one rule for all raw data is simpler. Published derived data credits LegiScan (CC BY 4.0, with a link) next to the LIS credit on the methodology and data pages (Phase 4).
- **Politeness.** The same fetch client and rules as LIS: at most 1 request per second, a descriptive User-Agent.
- **Action mapping.** LegiScan action text is matched against the same `sql/seeds/action_patterns.csv`. It is expected to repeat LIS History wording, but nobody has checked that yet, so the overlap check measures it. A pattern added for LegiScan carries a source scope in the seed and is reviewed like any other. The coverage bar is the same: zero unmatched rows in training sessions.
- **Event order.** `event_seq` is the action's position in the bill's LegiScan history, but only if Phase 1 shows that this order never goes back in date (as D-22 found for LIS). The overlap check compares the order of same-day events with LIS.
- **Current-state fields.** LegiScan's status, progress, last-action and current title or description fields are label sources only (invariant 1). Phase 1 puts every LegiScan field into RECON's timestamp classes.
- **Overlap check.** For 2023 and 2024, the LegiScan copy and the LIS legacy copy each run through the same code, from bronze to labels, and are compared bill by bill. The pass criteria are fixed now, before anyone has seen the data, so they cannot be tuned until the check passes. The check passes only if, for each session:
  1. the in-scope HB/SB sets match, and every difference is listed and explained;
  2. `enacted` agrees on at least 99.5% of in-scope bills (about 10 disagreements out of 2,000);
  3. `terminal_class` agrees on at least 99%;
  4. the date each milestone M1-M4 was reached agrees on at least 98% of (bill, milestone) pairs;
  5. the passed-both-chambers and enacted base rates are within 0.5 points of the LIS values.

  Also reported, though they do not decide the gate: per-bill event counts by type, same-day order, floor vote tallies, sponsor lists, and the member crosswalk match rate (D-25). The report lists every disagreement with its cause: `reports/overlap_2023_2024.md`, derived data only.
- **Why 2023-2024:** these are the only sessions where both sources hold complete regular sessions in the LIS era closest to LegiScan's.
- *Added 2026-12-17 (D-25):* 2027 party also comes from LegiScan, so the 2027 dataset is a live input after all. A weekly CI job fetches it, about 52 queries a year, and downloads only when the dataset hash changes. The key is the GitHub secret `LEGISCAN_API_KEY`. Only the people records are used live; bills, actions and votes for 2027 still come from LIS alone. If an in-scope 2027 patron has no party (for example a member elected in a special election and missing from the latest dataset), that is a sanity failure under invariant 9.

### D-29 A feature needs a valid source in every training session — decided 2026-12-17 (RECON risk 5, D-05 Option B)
- **Rule.** A v1.0 feature must be computable as of date d, the same way, from LegiScan (2016-2022), LIS legacy (2023-2024) and the LIS blob (2025-2027). For each feature, `model/feature_registry.yaml` lists the source fields in each source and the sessions it covers. A feature that fails the rule gets `status: excluded` and a reason; it can join a later version under D-18.
- **Why.** If a feature is missing for whole eras, the model learns that "missing" means "old session", which says nothing about the bill. The live forecast would also rely on a pattern seen in only a few sessions. The data source and the era are never features.
- **Known consequences:**
  - **Code sections and LIS subjects.** `Section.csv` and `CiBillSubjects` are current-only, exist only in the legacy files and are absent for 2027, so they are not features. Possible later replacements: "§" citations parsed from the introduced summary, if an introduced summary exists for every training session; AI topic tags from Phase 6, under the same condition.
  - **Hearing schedules.** House hearings appear only as History "Placed on … Agenda" events (2025 onward), and the Senate Docket covers limited dates. So `has_hearing_scheduled_next_3d` probably fails the rule; Phase 2 checks it.
  - **Vote margins.** These come from the tally written in the action text ("(15-Y 7-N)"), which every source has. They do not depend on the Vote.csv join (D-32).
  - **Patron party.** See D-25.
- **Parity test.** For 2023-2024, each feature in the model is computed from both sources and must agree on at least 99% of (bill, day) rows, with every difference explained.

### D-30 Parsing rules — decided 2026-12-17 (RECON risk 6)
- **CSV reader.** A tolerant reader with these steps:
  - decode each file with utf-8-sig and fall back to cp1252, recording which was used;
  - strip quotes and spaces from header names;
  - repair quotes only for the defects RECON lists, naming, counting and logging each repair;
  - reconcile row counts: physical records must equal parsed rows plus repaired rows, and any other mismatch is a contract failure;
  - parse dates with one explicit parser per era, never by guessing the format.
- **Event keys.** Events are keyed by (bill, date, file order), never by content (D-22), because the same action text can occur twice on one day.
- **LegiScan.** JSON with its own contract (D-28).

### D-31 Label derivation details — decided 2026-12-17 (RECON risk 7; extends D-27)
1. A "Left in <committee>" death is dated to the deadline, not to the action date. For example, the 2026 crossover actions are dated the day after crossover.
2. "Enacted, Chapter n" (after the governor's recommendation is adopted and the bill reenrolled) is an enactment, the same as "Approved by Governor-Chapter n".
3. Legacy continuation rows (seed event `continuation_line`) are merged into the row before them before pattern matching.
4. `incorporated_into` comes from `History_refid` in the new era, and from the parentheses in the action text in the legacy files and LegiScan (for example "(HB443-Hope)").
5. Veto rounds are counted separately: `veto_round` is 1 before the reconvened session and 2 after it. The split is at the reconvened session, not at the printed deadline.
6. Bills.csv `Carried_over` is never used (D-24, D-27).

### D-32 Vote ids and missing roll calls — decided 2026-12-17 (RECON risk 8)
- **Vote ids.** Parsed with one explicit format per era and chamber, using the formats RECON lists. An unknown format fails the contract for a training session; for 2027 it gives a warning and opens an issue.
- **Missing roll calls.** A History vote event without a matching roll call is allowed; in 2025, 93.4% join. The tally still comes from the action text (D-29). Member-level features such as party-line voting are null, with `has_roll_call = false`, and a test covers this case.
- **Join rate.** Each warehouse build logs the join rate for every session. Phase 2 sets the 2027 alert threshold.

### D-33 Phase 1 ingestion details — decided 2026-12-17 (Phase 1: sources, fetcher, contracts, bronze, backfill)
Choices made while building `ingest/`, each from what the real files showed:
1. **LIS sessions ingested** are exactly the D-05 table: legacy `231` and `241`, blob 20251, 20261 and 20271. 2024 Special Session I (20242) and 2026 Special Session I (20262) are not ingested: they hold budget bills (out of scope), four 2026 SBs filed after the 2027 scope was set, and no continuation a label depends on. Add them through `ingest/sources.py` if that changes.
2. **LegiScan session names** are short (`2021 Special I`, not "Special Session I"). The mapping matches name, year and the `special` flag together and fails on a missing or ambiguous session; it is checked against the live dataset list (RECON, "LegiScan").
3. **The Sponsors quote repair applies to both eras.** RECON listed the `"1" - Chief Patron` defect for the new era only; the legacy files have it too (`"1001" - Chief Patron`), hidden in Phase 0 by a lenient reader. It is the only repair any in-scope file needs. Every other malformed line fails the strict parse and therefore the contract.
4. **Contracts are generated, then frozen.** `scripts/gen_contracts.py` derives each rule from the real in-scope files. `nullable: false` means the column was never blank in any in-scope session. Accepted values for flag columns are those observed. The primary key is the first candidate that is unique in every session. Two candidates failed and were widened, for real reasons:
   - blob Sponsors: one member can be listed twice on a bill (`1 - Chief Patron` and `4 - Offered`), so the key includes `PATRON_TYPE`;
   - blob FiscalImpactStatements: one statement id can have several PDF versions, so the key includes `HST_URL`.

   Row bounds: a closed session must reach half its smallest observed count. Bills, History, Vote, Sponsors, Summaries and Amendments in the live session may not shrink by more than 1% between validated pulls. Regenerating a frozen contract needs `--force` and an entry here.
5. **LegiScan contracts warn on unknown fields.** A required field that is missing, or a field with the wrong JSON type, fails the contract. A new, unknown field is logged as a warning, because LegiScan has added optional fields over time (`alt_*`, `event_hash`, `bioguide_id`), and a new field cannot break bronze, which keeps every value. A missing CSV column still fails.
6. **Bronze typing.** Date and datetime columns are parsed with the era's single format and stored typed, with the original text kept as `<column>_raw`. Everything else stays text exactly as written, padding included. Vote.csv becomes one row per (roll call, member), with `line_number` and `member_position`; a roll call with no member votes keeps one row. LegiScan nested lists other than history, sponsors, texts and votes are kept as JSON text columns (`*_json`) on `legiscan_bills`, so no value is lost. Bronze files also carry `session_code` as a column, so readers should set `hive_types_autocast=false` (DuckDB otherwise reads the folder value as an integer).
7. **Redaction covers library logs.** httpx logs every request URL at INFO, query string included. A logging filter on the `httpx` and `httpcore` loggers passes every record through `redact`, and a test sets a fake key and searches all logs, the manifest and the error text for it.
8. **A minimal `ingest/run.py` was built early** so the backfill could start: `--sessions`, `--files`, `--legiscan-sessions`, `--backfill`, `--force` and `--dry-run`, with exit codes 0, 2 and 3. D-34.6 completes it.
9. **Contract corrections found by the backfill** (same day, before any downstream use):
   - legacy VoteStatements writes `Vote_Date` as ISO (`2023-02-22`), not the legacy `MM/DD/YY`, so its contract carries a file-level `date_format: '%Y-%m-%d'`. The generator now takes the format from the shape Phase 0 recorded for the file.
   - in legacy VoteStatements (20231, 20241) every `Legislator_ID` and `Recorded_Vote` value is SQL Server error text. The first generated contract froze that text as the "accepted values" of `Recorded_Vote`. The contract now declares both columns corrupt, with no value checks, and the generator refuses any flag value longer than 3 characters unless the column is declared corrupt. Phase 2 takes the member and vote from `Vote_Statement`.

### D-34 Phase 1 live archive, versions and CLI — decided 2026-12-17 (Phase 1: live archive, versions, CLI, guard, data dictionary)
1. **The hourly archive runs on the owner's Mac** under launchd until the D-04 bucket and the Phase 5 CI job exist. `scripts/install_hourly_archive.py` writes the plist with this checkout's absolute paths (so no machine path is committed) and runs `scripts/hourly_archive.sh` at minute 7 of every hour, which calls `ingest.run --live`. A Mac asleep at that minute runs the job once on wake. Logs go to `data/_local/logs/hourly/`.
2. **One run at a time.** `ingest.run` holds an OS file lock (`flock`) on `data/raw/.ingest.lock` for the whole run, so the hourly job and a run started by hand never write the manifest or a bronze partition at once. It waits up to 30 minutes, then exits 3. The OS drops the lock if the process dies.
3. **Bronze parts are named after their archive file** (`part-<stamp>__<sha12>.parquet`, not `part-<sha12>`). In the live session, a file that changes and later changes back must get a second part with its own fetch time, and a hash alone cannot tell the two apart. All bronze was rebuilt offline once to the new names (`--rebuild-bronze`); row counts are unchanged. A rebuild never empties a partition first: each part is replaced only after its successor is written, so a version that fails its contract leaves the last good part in place (invariant 9).
4. **Which live files keep every version:** Bills, Vote, Docket, Subdocket, Sponsors and Summaries (`sources.LIVE_VERSIONED_FILES`): the files that change during the day and record what happened today. Every other live file, every closed session and every LegiScan dataset keeps only its newest version in bronze; the raw archive keeps every version of everything. Which sessions keep versions is a fixed set, `sources.VERSIONED_SESSIONS` (`20271` now; add each new live session before it opens, never remove one), not "the live session in config", so 2027's version history cannot collapse when 2028 becomes live.
5. **A version that failed its contract fails every run while it is the newest version**, so a broken live file keeps the job failing (exit 2) and stays visible. Once a newer valid version replaces it, it is never validated again, not even under `--force` or `--rebuild-bronze` (it would only fail again and keep every later run at exit 2). Each run logs one info line per file with the number of superseded versions it skipped.
6. **New CLI options:** `--live` (the live session from `config/splits.yaml`, so the hourly job never names a year), `--rebuild-bronze` (no network: clear the partitions in scope and rewrite them from `data/raw/validated/`) and `--lock-timeout`. Each run ends with one `result` line per file (`archived`, `unchanged`, `absent`, `skipped`, `rebuilt`, `fetch_failed`, `contract_failed`) and a `done` line with the counts. Session codes and file names outside the registry are usage errors.
7. **The raw-data guard checks the whole git index,** not only the changed files: every tracked or staged path, read as the staged bytes (`git cat-file`), not the working-tree copy. Synthetic fixtures in `tests/fixtures/` look like LIS and LegiScan files on purpose, so they are allowed only if `make_fixtures.write_all` regenerates them byte for byte; an edited or real file in that folder fails. Any text file, whatever its extension (code and prose files excepted), is checked for the LIS shapes: a header holding every column of one of our LIS contracts, or the headerless Vote.csv shape, judged by line shape (a quoted id, then quoted member/vote pairs) because vote-id formats change by era and chamber. The detector recognises all 72 archived LIS files and all 12 LegiScan ZIPs. The key check runs only where `LEGISCAN_API_KEY` is set (the owner's shell; CI in Phase 5). The guard also fails on any tracked path that matches the clone's `.git/info/exclude`, which protects the files kept on the owner's machine without naming them in a tracked file. `pre-commit` is a dev dependency, and the hooks are local ones.
8. **The data dictionary is keyed by bronze names.** `ingest/contracts/descriptions.yaml` describes each bronze table and its snake_case columns once, shared by both LIS eras. LegiScan bronze columns are derived from the three LegiScan contracts by the same rules the bronze writer uses (dates gain `_raw`, lists and objects become JSON text), and a test checks that every column the writer produces from the fixtures is documented. The generator fails on an undescribed or unknown column, and `--check` (pre-commit now, CI in Phase 5) fails when the committed file is stale.
9. **LegiScan bill-level `votes` is kept as `votes_json`.** The 1.4 flattening dropped it, on the grounds that the `vote/` files hold the same roll calls. Every id does have a file (checked for 2020 and 2024), but only this list carries each roll call's `url` and `state_link`, so dropping it broke "keep every original value". LegiScan bronze was rebuilt offline.
10. **The hourly archive started late.** It was meant to start before anything else in Phase 1. It started at 2026-12-18T00:44:25Z (first live fetch), with the launchd job from 00:48Z, about seven hours after the phase began; the backfill and contracts came first. The hours between July 2026 and then are lost for good (RECON found 20271 files already changing hourly in December). From now on the job runs every hour.
11. **A failed hourly run is visible.** The job writes every exit code to `data/_local/logs/hourly/exits.log`, shows a macOS notification on a non-zero exit (a fetch failure, exit 3, can lose an hour; a contract failure, exit 2, cannot, because the file is archived before it is checked), and `install_hourly_archive.py --status` lists failed runs. Phase 5 replaces this with CI and a GitHub issue.
12. **LegiScan datasets are fetched one at a time** in `ingest.run`, so one failed download no longer blocks the sessions after it, and a dataset list that no longer matches the registry (`SessionMappingError`) is a contract failure (exit 2), not a traceback.

---

### D-35 One event log across sources and special sessions — decided 2026-12-18 (Phase 2)
- **Sources.** 2016-2022 from LegiScan history, 2023-2027 from LIS History.csv (legacy host for 2023-2024, blob for 2025+), plus provisional 2027 events (D-36). LegiScan 2023-2024 stays in bronze for the parity check only.
- **2021.** The regular session (20211) and Special Session I (20212) are one session under `20211`. LegiScan's 20212 record of a continued bill repeats its 20211 history and then goes on. 20 of the 11,300 repeated rows are missing from the 20212 copy, so the merge is a union with exact copies removed: same bill, date, chamber marker, text and occurrence number on that day. HB5001 and HB5002 exist only in 20212 and are filed under 20211.
- **2022.** The 47 bills "Continued to 2022 Sp. Sess. 1 pursuant to HJR455" take their later rows from the 20222 record, merged the same way (D-27.4). The rest of 20222 is a separate special session and out of scope. 45 of the 47 are in scope (HB29 and HB30 are budget bills): 20 enacted and 25 failed.
- **Order.** `event_seq` orders by event date, then source (regular session, then special session, then provisional), then file order (D-22).
- **Continuation to a special session is not terminal.** The seed rows for "Continued to <year> Sp. Sess." and the 2021 wording "Continued to Special Session 1 in X" now have terminal class `none`: the bill goes on under the same number. In 2016-2026 only 2021, 2022 and the 2026 budget bill HB30 use them.
- **Seed changes.** `action_patterns.csv` gains `priority` (dbt seeds do not keep file order) and `not_pattern`, because DuckDB's RE2 engine has no lookahead; the one lookahead row became a pattern plus a `not_pattern`. 40 rows were added for LegiScan-era wording (2016-2022) so that no in-scope action in a training session is unclassified. Two fixes changed classifications. (1) Row 50, `<Committee> Substitute agreed to`, matches regardless of case, so it was swallowing 3,369 floor-passage rows ("Passed Senate with substitute (25-Y 15-N)"); it now excludes text that starts with a floor or committee verb. (2) "Acts of Assembly Chapter text reprinted (CHAPnnnn)" is its own event type, `chapter_text_reprinted`, because for 2026 HB329 it is the only row that carries the chapter number. `scripts/recon/action_vocab.py` follows the same rules, and a test checks that the SQL and Python matchers agree on every distinct string.

### D-36 Provisional live events from hourly Bills.csv versions — decided 2026-12-18 (Phase 2)
- For the live session, each hourly Bills.csv version's four last-action fields (House, Senate, conference, governor) give dated actions. Each distinct (bill, chamber, date, text) is kept once, with `first_seen_utc` set to the fetch time of the first version that showed it.
- **No double counting.** History is nightly and complete for every date it covers. A provisional event is kept only if it is dated after the last History date for that bill. Text matching cannot do this job, because Bills.csv and History word the same action differently ("Left in Committee Education" against "Left in Education").
- **Invariant 1.** The last-action fields are current-state for a closed session, so they are read only from versioned sessions, version by version. Each version is what LIS published at that hour.
- **Finding (2026-12-18).** The 2027 History.csv holds only the 443 carryovers' 2026 history. Their "Left in" deaths on 2026-11-17, and every action on the 62 new 2027 bills, exist today only as Bills.csv last actions. The provisional path is the only 2027 event source until LIS starts refreshing the 2027 History.csv.

### D-37 Outcome label rules as built — decided 2026-12-18 (Phase 2; extends D-27 and D-31)
1. **Reopening.** A terminal event no longer counts when a later event reopens the bill: "Reconsidered by …", "Removed from the table", or any later M1-M3 milestone. This covers the four reversed 2026 bills.
2. **Class and date.** Among terminal events after the last reopening, the **last** decides the class (D-27). The **first event of the final run of that class** decides the date. So a 2026 bill "Continued to 2027", then "Left in" on 2026-11-17, failed on that day. A bill passed by indefinitely on Feb 1 and then "Left in" at crossover died on Feb 1.
3. **Implicit deaths.** A bill with no valid terminal event dies at the first deadline its stage was subject to: crossover if its own chamber had not passed it, adjournment if both chambers had not, the governor's deadline after enrolment, and the reconvened session after a veto. Then:
   - a veto issued on or after the reconvened session ends the bill on the veto date (2025 HB1716);
   - a bill continued to a special session, or one that moved after every config deadline, dies on the session's last chamber action before September. That date is taken from the data, because neither special session has a calendar in config. It is approximate: 2022's is 2022-07-28, and 2021's is 2021-04-07, the reconvened day, a little later than the special session's own end.
4. **Open.** Only a live-session bill can be `open`. It stays open, with no resolution date, until the data runs past its deadline (`dim_session.data_through_date` > the deadline). The deadline day itself is still live: the floor votes on crossover day. A bill dated by the fallback rule stays open until outcomes settle (`final_outcomes_settled`). An enrolled bill the governor returned with amendments waits for the reconvened session and the governor's second look (`reconvened_return_deadline`), not the first deadline. The wall clock is never used, so rebuilding on another day gives the same labels. *Added after the leakage audit.*
4b. **No date earlier than the bill's own actions.** A "Left in" date is the latest deadline on or before the action, but never earlier than the bill's last action before it. A provisional event dated after the day it was first seen fails the build. *Added after the leakage audit.*
5. **`incorporated_into`.** Taken from History_refid (new era), then the parentheses in the action text, then the surviving bill's own "Incorporates <bill>" row (LegiScan's "Incorporated by <committee>" rows name no bill), then the subcommittee's "recommends incorporating (<bill>)" row. 36 of 1,012 incorporated bills (2016-2026) still have no target. Their `policy_enacted` is 0, which may understate it.
6. **Vetoes.** `veto_round` is 1 if the last veto came before the reconvened session and 2 on or after it. `veto_overridden` is true only if the bill was then enacted. No override succeeded in 2016-2026: in 2016 the House overrode HB298 and HB587, and the Senate sustained both.
7. **Budget bills.** The title rule is an exact match on "Budget Bill." 2020 SB526, "Budget bill; broadband and economic development.", is an ordinary bill. `config/excluded_bills.yaml` now lists 2027 HB1600 and SB900, whose title is "Budget Bill." in Bills.csv on 2026-12-18.

### D-38 Warehouse runner — decided 2026-12-18 (Phase 2; implements D-11)
- `ingest/build_warehouse.py` first writes `config/session_calendar.yaml`, `political_context.yaml` and `excluded_bills.yaml` to Parquet in `data/warehouse/config/`, which dbt reads as sources. SQL therefore never hardcodes a date.
- It runs dbt (`build`, or `test` with `--tests-only`) in a child process from the repo root. dbt-duckdb keeps its database connection open for the life of its process, which would lock out the row-count step that follows.
- After the build it logs each model's row count. Any failed model or test exits 1; a config error exits 2.
- One dbt thread, so builds are repeatable (a slow test builds twice and compares every table). dbt target, logs and packages live in `data/warehouse/` (gitignored). dbt-core 1.12.8 and dbt-duckdb 1.12.0 are pinned.
- **Assertions.** Training-session actions that no pattern matches fail the build (`sql/tests/unmapped_actions.sql`). For the live session they are a warning (`unmapped_actions_live.sql`), so a new wording during session is reviewed without stopping the hourly build.

### D-39 Members, party and the crosswalk as built — decided 2026-12-18 (Phase 2; implements D-25)
- **Person key.** `dim_member` is one row per (session, `person_key`). `person_key` is the LegiScan `people_id` as text; a member LegiScan never lists gets `lis:<member_id>` (today only Sonia Vasquez Luna, H0408).
- **LegiScan people for 2025 and 2026.** Phase 1 had fetched LegiScan for 2016-2024 and 2027 only, which left D-25's "every session" short. Both are now in the registry with role `party_people`, which loads `legiscan_people` only (`ingest.run.legiscan_tables_for`).
- **Crosswalk (`dim_member_crosswalk`).**
  - **Inputs.** Members.csv has no district, so matching uses chamber and name: the LIS name must end with LegiScan's surname. The score is the number of shared given names (first name or nickname), plus 0.5 when first initials agree, summed over the member's sessions.
  - **Fallback.** A member with no same-session candidate is matched against every LegiScan person (Bagby: LIS House 2023, LegiScan already Senate).
  - **Name cleanup.** Clerk notes ("- to resign 12/31"), suffixes and quotes are stripped. Members who appear only in Sponsors.csv are included (2023: Campbell, Keam, Kiggans).
  - **Result.** 225 LIS member ids: 222 matched by same-session name, 1 by the fallback, 2 through the reviewed seed `sql/seeds/member_crosswalk_manual.csv`, 0 unmatched.
  - **Seed.** Emily M. Jordan (S0116) is LegiScan 19473 "Emily Brewer", formerly H0291; Vasquez Luna has no LegiScan record.
  - **Check.** On every in-scope 2023-2024 bill, the filing chief patron from LIS, through the crosswalk, is LegiScan's chief patron: 2,060 of 2,060 and 2,280 of 2,280.
- **Gaps in a session's LegiScan list.** LegiScan 2027 lacks four sitting delegates (Torian, Don Scott, Kirk McPike, Andrew Rice). Their latest earlier LegiScan record is carried forward, marked `party_source = 'legiscan_prior_session'`; only earlier sessions are used.
- **Party overrides.** `sql/seeds/member_party_overrides.csv` is keyed by (session, `person_key`) and remains the only non-LegiScan party source. It has one row: Vasquez Luna, 2027, D, from her official House page. That row fills a gap; it does not correct LegiScan, and the owner should confirm this use. *Confirmed by owner 2026-12-19 (D-43).*
- **Majority-party check** (`sql/tests/member_majority_party.sql`). It weights each member by roll-call votes cast (yea, nay or abstain) in the session.
  - **Why not people.** LegiScan lists departed members and their replacements: the 2017 Senate has 44 people, 22 D and 22 R.
  - **Why not districts.** LegiScan's 2024-2025 districts are pre-redistricting numbers.
  - **Fallback.** A session with no roll calls (2027 before day 1) counts people.
  - **Result.** It passes for every session, 2016-2027.
- **Not built: leadership and chair roles.** No loaded file names them: CommitteeMembers.csv is in member-number order, not chair first, and LegiScan has no roles. The 2023-2025 Vote.csv records the House Speaker's vote as `H0000`; its party stays unresolved (`fact_vote.n_members_unmatched`). This is an open question for the owner.
  - *Answered by owner 2026-12-19 (D-43):* dropped from v1. `H0000` occurs in 2023 and 2024 only, and now takes its party from one override row per session.

### D-40 Committees — decided 2026-12-18 (Phase 2)
- **Family.** `committee_family_key` ("H:Courts of Justice") is the stable key across renames. The reviewed seed `sql/seeds/committee_names.csv` maps every name seen in LIS Committees.csv (2023-2027), LegiScan referrals (2016-2024) and action text onto 25 families: 14 House and 11 Senate.
  - House: Commerce and Labor = Labor and Commerce = Commerce and Energy; Science and Technology → Communications, Technology and Innovation; Militia, Police and Public Safety → Public Safety; Health, Welfare and Institutions → Health and Human Services.
  - Senate: Judiciary = Courts of Justice; Finance → Finance and Appropriations; General Laws → General Laws and Technology.
- **Money committees** are House Appropriations, House Finance and Senate Finance and Appropriations: the committees that handle spending and revenue. *Confirmed by owner 2026-12-19, House Finance included; the reason is in D-43.*
- **Event committee.** `fact_bill_event` reads the committee name from the action text in every era ("Reported from X", "Left in X", "Referred to Committee for the Judiciary", …). It takes the first committee from "X and referred to Y": the key is the committee the action names, not the one holding the bill afterwards. There is no fallback to the LIS refid: only 2025-on rows carry one, so it would fill the column for one era alone (D-29), and it added only 17 procedural rows. In 2016-2026, 1 committee mention out of 94,111 stays unresolved ("Privileges and Rereferred to Elections"); the build allows at most 0.1% per session.
- **`dim_committee`** is one row per (session, family) for each committee that acted that session. It carries the session's most-used name, its LIS id (only in sessions whose LIS list has it), its LegiScan id and `is_money_committee`.

### D-41 Votes — decided 2026-12-18 (Phase 2; implements D-29 and D-32)
- **What counts as a vote.** `fact_vote` has one row per event that carries a "(n-Y n-N)" tally. Yeas, nays and abstentions come from the text.
- **Duplicate record lines.** Legacy LIS and LegiScan write a floor vote twice (the action and a "VOTE: …" line). The k-th action and the k-th record line with the same bill, date, chamber and tally are one vote, and the action inherits the record line's vote id. Extra record lines remain separate votes; 2024 HB30 has six budget-amendment votes at 54-45.
- **Vote-id formats** (one pattern each; an unknown format fails the build for training sessions and warns live): `floor` `[HS]V9999`; `house_floor_numeric` (7 digits in 2025, 8 in 2026); `committee_short` `[HS]99V9999` (one-digit committee numbers too, "S5V2819"); `subcommittee_short` `[HS]9999V9999`; `committee_long` `[HS]99V9999999`; `subcommittee_long` `[HS]99999V9999999`.
- **Roll-call match, LIS.** The vote id is looked up in that session's Vote.csv. A carried-over bill's interim votes (dated before day 1) are looked up only in the previous session's file, because ids restart each year and a reused id could otherwise match a later roll call: all 837 votes of 2027 are 2026 interim votes.
- **Roll-call match, LegiScan.** An event matches a roll call on the same bill, date and chamber with the same tally, and repeats pair in order. The tally is parsed from the roll call's `desc`, because in 2016 the House `yea` field runs 1-3 above the official count; this raised the 2016 match rate from 65% to 95%.
- **Results.**
  - Join rate: 91.9% (2021) to 99.9% (2024).
  - Member-level counts agree with the text tally on at least 98.3% of matched votes in every session.
  - Every member-vote resolves to a party except the Speaker placeholder `H0000`. *2026-12-19 (D-43): `H0000` now has a party too, from one override row per session.*
- **Alert.** The 2027 alert threshold is 90%, once there are 50 votes (`sql/tests/fact_vote_live.sql`, a warning). Each build logs the rate per session (`event=roll_call_join_rate`).
- **`is_party_line`.** At least 90% of each party's yea-or-nay voters are on opposite sides. It is null without a roll call or when a party cast no yea or nay.

### D-42 Patrons, versions, dockets and the other dim_bill fields — decided 2026-12-18 (Phase 2)
- **`fact_patron`** uses one source per era: LegiScan before 2023, LIS from 2023. The filing chief patron is the lowest order, and later chief patrons are `successor_chief_patron` (2023 SB1322: McClellan, then Hashmi).
  - When Sponsors.csv has dropped a chief patron who left the chamber, the chief patron comes from Bills.csv `Patron_id` (17 bills). `Patron_id` is the filing patron, not the current one: on all 58 bills of 2023-2025 with a successor chief patron, it names the filing patron.
  - Every in-scope bill has exactly one chief patron with a party; the build fails otherwise (D-25).
  - Co-patrons are `current-only` (RECON).
- **`dim_bill`** gains three fields:
  - `chief_patron_id`: the filing chief patron's `person_key`.
  - `introduced_title`: the bold catchline of the introduced summary. It exists only for LIS sessions (99.4-100%), because LegiScan has only current titles, so it is NULL for 2016-2022.
  - `companion_group_id`: in-scope HB and SB in one session whose current titles match after normalization, when the group spans both chambers. It is built from current titles, so it is for evaluation clustering only, never a feature. Exact introduced-summary matches (LIS only) agree on 1,096 pairs; title matching adds 508 more and misses 241. *Confirmed by owner 2026-12-19 (D-43): title matching in every era.*
- **Not built: `is_by_request`.** No loaded file marks "By Request": not Sponsors, Bills, History or LegiScan; 5 summaries mention it in prose. This is an open question for the owner. *Answered by owner 2026-12-19 (D-43): dropped from v1.*
- **`fact_bill_version`.** Text versions are dated: LIS Bills.csv `Full_text_doc/date` 1-6, LegiScan text metadata. Summaries carry a stage but no date. The legacy 2023 Summaries file also holds 93 summaries of 2022 bills that 2023 Bills.csv does not list; they are dropped.
- **`fact_docket`.** It holds LIS Docket and Subdocket rows (Senate only, 2025-2026) with `first_seen_utc`. Historical dockets were fetched after the fact, so they are not as-of data (D-29).
- **Exclusion.** 20161:HB9999 is a LegiScan test record ("Test of a bill. Please disregard."). It is excluded through the `other` list of `config/excluded_bills.yaml`, with reason `not_a_bill`.
- **Runner.** `ingest.build_warehouse` always passes `--full-refresh` to `dbt build`, because otherwise dbt keeps an existing seed table's columns and a changed seed fails to load.

### D-43 Owner answers to the Phase 2 questions — decided by owner 2026-12-19 (Phase 2)
1. **Leadership and chair roles: dropped from v1.** No loaded file has them (D-39). *v1.1 idea:* a reviewed seed of Speaker, floor leaders and committee chairs per session from the clerks' sites, for features like "patron chairs the committee holding the bill".
   - **The Speaker's vote.** LIS Vote.csv records it as `H0000` in 2023 (1,414 roll calls) and 2024 (1,760). `sql/seeds/member_party_overrides.csv` has one row per session, with person key `lis:H0000`: 2023 R (Todd Gilbert), 2024 D (Don Scott, elected 2024-01-10, day 1), source `https://history.house.virginia.gov/speakers_and_clerks`. `fact_vote` uses it only when a LIS vote key has no crosswalk row, so `dim_member` gains no placeholder member. Every member vote on every roll call now has a party; the build fails otherwise.
2. **`is_by_request`: dropped from v1.** No source marks it (D-42). The glossary feature is not built.
3. **Overrides may fill gaps** as well as correct errors, each row with a cited source (amends D-25). Rows today: Vasquez Luna 2027 (D), `H0000` 2023 (R) and 2024 (D). A build check fails on any row without a source or that matches no member or vote.
4. **The four 2027 delegates LegiScan lacks** (Torian, Don Scott, McPike, Rice) keep their 2026 record, and `dim_member.is_carried_forward` flags those rows. A test fails if any other row is carried, which would mean LegiScan dropped someone new.
5. **Companions are matched on title in every era** (D-42), for confidence-interval clusters only.
6. **House Finance is a money committee.** It takes the bills that change taxes and revenue, as Appropriations takes spending; the Senate handles both in one committee (Finance and Appropriations). Counting only Appropriations would make the House and Senate definitions differ (invariant 7), and a House bill's fiscal fate can be decided in either House committee.
7. **2021 Special Session I dates** come from DLS calendars and History. The DLS 2021 calendar covers only the 30-day regular part, and DLS has no Special Session I calendar, so:
   - `adjournment_sine_die` 2021-03-01 (`verify`). History has the last floor votes and 36 "Left in" actions that day, and only enrolling and governor actions after it. This adjournment ended the merged 20211 + 20212 session; the printed day 30 (Feb 11) was the regular part's.
   - `special_session_adjournment` 2021-03-01 (`verify`, new optional date). A bill continued to a special session now dies at that session's adjournment when the calendar has the date, and otherwise at the session's last chamber action, as before (D-37; 2022 has no such date).
   - `governor_action_deadline` 2021-03-31 (`estimated`: adjournment + 30 days). History agrees: the last approvals before the reconvened session are dated 03-30 and 03-31.
   - `reconvened_session` 2021-04-07 stays `verify`, now sourced to History (359 chamber actions that day).
   - No committee action deadline: History shows no cluster of "Left in" actions before adjournment.
   - **2020 adjournment** (the other `verify` date the label audit named) is now 2020-03-12, not the printed day 60 (03-07). The session ran on to finish the budget; the last floor votes and 22 "Left in" actions are on 03-12, and approvals end on 04-11, exactly 30 days later, matching the config's governor deadline.
   - **Status convention.** A date confirmed by History but printed by no DLS calendar keeps `verify` with its History evidence, as 2022's carryover deadline does; a date computed by rule is `estimated`.
   - **Effect on labels.** No terminal class, `enacted`, `policy_enacted` or death stage changed. Resolution dates moved for 12 bills in 2020 (03-07 → 03-12) and 49 in 2021: most to 03-01, 8 to 03-31 and 3 to 02-05. One golden fixture date changed with it: 20201 SB364, "dies at adjournment", 2020-03-07 → 03-12; the rule it tests is unchanged.
   - **Leakage audit of this change.** Realized dates (2020 and 2021 adjournment and governor deadline, 2021 reconvened session, `special_session_adjournment`) describe what happened, so they serve labels only. Features and backtest checkpoints must use scheduled dates (DLS: 2020-03-07; 2021-02-11 for the regular part); a `scheduled_adjournment` column comes with the checkpoints. The `dim_session` header says so.
   - **"Left in" dating (amends D-31.1 and D-37).** A "Left in" is dated to the latest deadline on or before it that the bill had not already passed: never before the bill's own earlier actions, and never crossover for a bill its own chamber passed. With no such deadline it is dated the day it was recorded. This changed 24 resolution dates across 2019-2024 (1 to 18 days later, no class change). Example: 2021 HB2313 was left in a Senate committee on 02-23, during Special Session I, and was dated 02-05 before. The old rule clamped such deaths to the bill's last earlier action, a day it was still alive (2023 HB2192: a DPB impact statement on 02-21, "Left in" on 02-24).
   - **Guard.** A bill continued to a special session that was later enrolled is dated by its stage deadline (a veto stands until the reconvened session), not by the special session's end. No bill is affected today; a build check covers it.
   - **Live member party.** A live-session member vote with no party is a warning, not a build failure (`fact_vote_live.sql`), so a special-election winner LegiScan does not list yet cannot stop the hourly build. Training sessions still fail.
8. **The 10-bill label spot-check against LIS bill pages is the owner's.** The sample is unchanged, except that 20201 SB364 is now dated 2020-03-12.
9. **The other open questions, decided on the recommendation:**
   - **2027 History before day 1.** It holds only the 443 carryovers, so the new 2027 bills' events come only from provisional Bills.csv events (D-36). Accepted as expected before day 1. *(Correction, final leakage audit 2026-12-20: filing-day and prefile rows of `feat_bill_day` do read events, so for new 2027 bills they read provisional events only; see D-50.)* The live freshness check of Phase 5 alerts if History still lacks new bills after day 1.
   - **The recon-helper test change** stands. "Continued to 2026 Sp. Sess. 1" and the two 2021 wordings are non-terminal under D-27.4 and D-35.
   - **The D-35 seed reclassification** stands. The floor-passage fix (3,369 rows) never touched enactment labels, and the Phase 0 RECON figures still match exactly.
   - **Dates in this log** are UTC dates, as in the earlier entries.

### D-44 Reviewed history corrections; the 2021 regular-session chapters — decided by owner 2026-12-19 (Phase 2)
- **The gap.** Eight 2021 bills stop at "Enrolled" (2021-02-08) in LegiScan, with no governor action and no chapter: HB1743, HB1768, HB1825, HB1859, HB1927, HB1949, HB2333, SB1445. LegiScan's own status for them is 3 (Enrolled), and its Special Session I dataset has no copy of them. So the labels said `failed` at the governor stage, which cannot be right: an enrolled bill is signed, vetoed, amended or becomes law.
- **Owner decision:** fix them with a reviewed correction seed. Confirm each bill's final status on the LIS website or in the 2021 Acts of Assembly, not the LIS API; a bill that cannot be confirmed is excluded from training as a data gap.
- **Result: all eight confirmed enacted**, so none is excluded. Each was read on 2026-12-19 from its legacy LIS website page, `https://legacylis.virginia.gov/cgi-bin/legp604.exe?211+sum+<bill>`. They are 2021 Regular Session Acts of Assembly Chapters 1-8, the only chapters of the regular session:

  | Bill | Approved | Chapter | Effective |
  |---|---|---|---|
  | HB2333 | 2021-02-15 | 1 | 2/15/21 |
  | SB1445 | 2021-02-15 | 2 | 2/15/21 |
  | HB1743 | 2021-03-01 | 3 | 7/1/21 |
  | HB1768 | 2021-03-01 | 4 | 7/1/21 |
  | HB1825 | 2021-03-01 | 5 | 7/1/21 |
  | HB1859 | 2021-03-01 | 6 | 7/1/21 |
  | HB1927 | 2021-03-01 | 7 | 7/1/21 |
  | HB1949 | 2021-03-01 | 8 | 7/1/21 |

- **How a correction is applied.** `sql/seeds/history_corrections.csv` holds the missing history row, copied verbatim from the page ("Approved by Governor-Chapter 3 (effective 7/1/21)"), with its date, marker, the expected outcome and chapter, the Acts volume, the reason and the source URL. `stg_history_unified` adds these rows as one more source (`source_era = 'lis_website'`), ordered after every source row of the same day. They then pass through the same action matcher and label rules as all other rows; `fact_bill_event.source` is `correction`. A label is never overridden directly.
- **Checks.**
  - Each seed row must yield exactly its recorded outcome, chapter and date.
  - A row fails the build once its source carries the same action itself, and is then removed.
  - In every closed session, an in-scope enrolled bill must have a governor action (approval, veto, amendments, re-enrolled enactment) or a chapter. A "Governor's Action Deadline" notice does not count.
  - A row is also flagged once its source carries any approval, veto or chapter for the bill, in any wording or on any date.
- **Effect.** 8 bills change from failed to enacted, and 2021 HB2328, incorporated into one of them, becomes `policy_enacted`. 2021 enacted rises from 551 to 559, which equals the bills that passed both chambers (559), as it must in a year with no veto. No other label changed.
- **Open, before features or Acts links:**
  - carry the chapter's source session (`20211` or `20212`) into the label, so a chapter is unique per Acts volume;
  - list `source`, `source_era` and the other source columns in `model/forbidden_columns.yaml` when it is created, so the eight corrected (all enacted) bills cannot be told apart by their source.
- **Chapter numbers repeat in 2021.** The merged 20211 session (D-35) spans two Acts volumes: Regular Session Chapters 1-8 and Special Session I Chapters 1-556. A chapter number is therefore unique only within its volume (`acts_volume` in the seed); nothing keys on `chapter_number` alone.
- **Scan of every LegiScan session (2016-2022)** for in-scope bills that reached Enrolled with no governor action or chapter, before the corrections:

  | Session | Bills |
  |---|---|
  | 2016 | 0 |
  | 2017 | 0 |
  | 2018 | 0 |
  | 2019 | 0 |
  | 2020 | 0 |
  | 2021 | 8 (the bills above) |
  | 2022 | 0 |

  The LIS sessions 2023-2026 also have 0. The counts use real governor actions only. A leakage audit asked whether bills carrying only a deadline notice were hiding; rerun that way, the result is the same. Two wider readings found no further gap:
  - **LegiScan's status field.** No other in-scope bill is at status 3 without governor action. 2022 SB591 is at status 3, but its events include the governor's amendments.
  - **Passed both chambers but never enrolled.** These are conference failures, 8-26 a session in both eras, at similar rates. They are real outcomes, not gaps.

### D-45 Diagnostic BI marts — decided 2026-12-20 (Phase 2)
- **What they are for.** The committee and legislator dashboards and the scorecard's base rates. They describe whole sessions with hindsight, so **no feature reads a mart**; the feature layer recomputes the few priors it needs from earlier sessions only (D-46). Each mart's SQL header gives every metric's numerator, denominator and exclusions.
- **Committee stays (`fact_committee_stay`).** A stay is the time a bill spends in one committee: from the event that sends it there ("Referred to …", "Rereferred to …", "Reported from X and referred to Y", "Motion to rerefer to Y agreed to", "Recommitted to …") to the next event that takes it out (a report, discharge, kill, continuance, incorporation, withdrawal, a new referral, or a floor event as a safety net). Subcommittee rows, which name no committee, belong to the stay they fall in. "Tabled in X" is not an exit: a tabled bill is left in the committee at the deadline. 48,813 stays in 2016-2027. Known gap: 246 floor motions "to rerefer to committee" name no committee and open no stay.
- **Kills (`label_committee_fate`).** A committee killed a bill when the bill's last stay was there, ended in a kill, a continuance or no exit, and the bill's final outcome is failed or continued. So a bill passed by indefinitely, then reconsidered and enacted, is not a kill (D-27), and withdrawn or incorporated bills are counted separately. It is a label table: only the mart and the prior-session rates of D-46 read it.
- **`mart_committee_bi`** (per committee family × session, live 2027 included): referrals, kill rate, no-vote death rate (killed with no recorded tally in the committee or its subcommittees), share of kills after a subcommittee recommendation, median days from referral (or day 1) to the first (sub)committee action, amendment and substitute friction, party-line share of committee votes with a matched roll call, the money-committee flag, and for 2027 the open backlog and days to the next scheduled deadline.
  - **Finding:** in 2016-2017 most House subcommittee kills were voice votes, so 61-67% of committee kills have no recorded vote, against 17-42% from 2018. That is a change in practice, not in the source.
- **`mart_legislator_bi`** (per member × session): bills filed as chief patron, the share reaching M1-M4 against the chamber median, a bipartisan co-patronage index, and a simplified legislative effectiveness score.
  - **Co-patrons** are final lists (RECON: current-only). That is valid for describing a closed session, never for features.
  - **LES**, after Volden and Wiseman (2014): five equally weighted stages (filed, M1, M2, M3, M4); each member's share of the chamber's weighted total per stage, summed and scaled by N/K (N members, K stages any bill has reached), so the chamber mean is 1. Weight 2 for a bill whose first referral is to a money committee (fiscal from filing), else 1; the weight never depends on how far the bill went. Chair and leadership flags are not built (D-43).
- **`mart_session_funnel`** (per session × chamber of origin × patron party): bills reaching M1-M4. Its totals reconcile with `label_bill_outcome` (a build check).
- **`mart_topic_velocity`** is an empty view with its final columns. **There is no topic source for the live session:** LIS subject tags (`ci_bill_subjects`) exist for 2023 and 2024 only and are absent from the new LIS files (2025-2027), and LegiScan's subjects cover only 2017, 2021 Special Session I and 2022-2024; both are current-only. It fills once topics are tagged from introduced text (Phase 6) and forecasts exist (Phase 3). The gap is noted in `docs/DATA_DICTIONARY.md` (`ci_bill_subjects`).

### D-46 The point-in-time spine and the v1.0 features — decided 2026-12-20 (Phase 2)
- **Gate (D-28).** *(Superseded by D-47: the check passed and the gate is open; sizes in D-49.)* The 2023-2024 overlap check has not been run, so the spine and features cover the **LIS sessions only (2023-2027)**, and the prior-session rates read LIS sessions only. The dbt var `include_legiscan_sessions` (default false, `sql/dbt_project.yml`) opens the gate; it is flipped in the commit that records a passed check. With the gate open (tried on a scratch copy of the warehouse, not committed) every model and assertion passes and the spine has 1,157,173 rows (23,205 bills).
- **Spine rows (`spine_bill_day`).** Prefiled bills get their filing day, day 0 (the day before day 1, the launch checkpoint) and a weekly row before that; from day 1 a row every day. **Rows stop the day before `resolution_date`** (`snapshot_date < resolution_date`), not on it: with end-of-day features, the resolution day's row already contains the deciding event and would be trivially predictable. This tightens "to its resolution date inclusive" for that reason (raised by the D-44 leakage audit). An unresolved live bill runs to `data_through_date`.
  - **Same rows in training and live** (leakage audit). Training labels date a deadline death to the deadline, but the live data shows the "Left in" a day or two later (2026: 1 day; 2023: 2). Without a rule, live would score bills on days on which the training set has no such bill. So a row is also dropped when, from events dated on or before d only, the bill is **dead by rule**: its own chamber has not passed it and d is on or after crossover (unless it was introduced after crossover by rule suspension, as 2018 HB1610 and 2019 SB1788 were), or it sits in a committee whose scheduled deadline is d or earlier. Live scoring applies the same rule, so those bills get no forecast on those days. And rows are dropped while a bill's latest terminal event (PBI, continued, floor defeat …) has not been undone by a reopening event (reconsidered, removed from the table, a later M1-M3). Live cannot know that a reconsideration is coming, so training must not keep those days only for the bills later reopened (16 of 21 such 2026 bills were enacted). HB496 (2026, continued 02-06, reconsidered 02-13) is the fixture.
  - **Carryovers.** Those resolved before day 1 get no rows (D-24). A carryover alive on day 1 (only 2019 SB208 and SB944, so far) becomes this session's bill on day 0. A live carryover with no resolution yet keeps its rows (a NULL-safe test; none exists today).
  - **Size** (gate closed; with it open see D-49). 460,606 rows for 2023-2027 (8,594 bills): 2023 90,722; 2024 128,830; 2025 100,216; 2026 140,507; 2027 331 so far (56 bills, prefiling).
- **Scheduled dates (D-43).** `dim_session.scheduled_adjournment_date` is the end printed on day 1: config `scheduled_adjournment` where it differs from the realized end (2020: 03-07, ran to 03-12; 2021: 02-11, continued as Special Session I to 03-01), else `adjournment_sine_die`. Phase and the calendar features use it. The Governor proclaimed the 2021 special session on 2021-02-04, so from then on the expected end was about Mar 1; modelling that revision is left for when the LegiScan sessions enter the spine (done, D-49).
- **Features (`feat_bill_day`, `model/feature_registry.yaml`).** 34 active features and 23 excluded candidates, each with its as-of rule, sources per era and reason. Active: calendar (`session_day`, `frac_of_session`, `phase`, days to crossover, committee deadline and scheduled adjournment, short session, continuation allowed, prefiled, days since introduction, Senate bill); stage (`current_stage`, `days_in_stage`, event counts, subcommittee recommendation, substitute, amendment count, money-committee rereferral and pending); patron (party, majority in the bill's chamber of origin, governor's party, unified government, shrunk prior pass rate, bills this session); committee (current family, shrunk prior kill and no-vote death rates, backlog); votes (last margin, minimum margin, close votes, floor votes).
  - **Excluded** (D-29 unless stated): hearing schedules and heard-and-held (no docket before 2025); fiscal impact (LIS only); seniority (left-censored at 2016); roles and chairs (D-43); `is_by_request` (D-43); co-patron counts (current-only); patron on committee (no LegiScan memberships); party-line last vote (no value on 3.5-8.8% of 2016-2023 votes against 0.1-0.7% from 2024, so missingness marks the era); Code sections, emergency clause, commission recommendation, companions, similar prior bills, times introduced, prior veto × governor change (no introduced text or title for 2016-2022 without about 26,000 LegiScan text queries); topic; `is_carryover` (almost constant in the spine: only 2019 SB208 and SB944 survived a fall deadline, D-24); `patron_prior_bills` (a session counter, below).
  - **Event counts** use 36 event types that every era writes at similar per-bill rates. Left out because their frequency marks the era: "Placed on … Agenda" (blob only, 1.56 a bill), impact statements (LIS only, 1.66-1.71), "VOTE:" record lines (0.66-0.70, nearly absent in the blob), procedural rows (0.15 / 0.07 / 0.71 a bill in LegiScan / legacy / blob), passed by for the day (0.19 / 0.17 / 0.76), "House committee offered" (0 / 0.66 / 0.36), subcommittee "recommends referring" (0.05 / 0.09 / 0.001; the blob words it "reporting and referring", which the recommendation feature maps to report), floor substitutes and floor amendments (the blob's "Senator X Substitute agreed to" is a floor amendment, the legacy "Substitute by Delegate X" a floor substitute, and floor amendments include rejected and withdrawn ones; leakage audit). The amendment count leaves out floor amendments for the same reason.
  - **Votes** leave out the unpaired "VOTE:" record lines (D-41), which only legacy LIS and LegiScan have, and which counted some floor votes twice there. After the fix, floor votes per bill past M2 are 3.30 / 3.11 / 3.24 in LegiScan / legacy / blob (gate-open scratch build).
  - **Priors** use a **fixed window: the two allowed sessions just before the row's session** (one odd, one even year), and are NULL unless both exist. Over "every earlier session" the counts would grow with the length of the data and act as a session counter (live 2027 would see 4 earlier sessions against 0-3 in training; leakage audit). Rates shrink toward a parent mean in the same window: patrons with prior strength 10 bills toward the enactment rate of patrons with the same chamber and majority status, committees with 20 referrals toward the chamber's kill rate. With the gate closed, 2023 and 2024 have no prior rates; with it open, 2016 and 2017 have none. The raw count `patron_prior_bills` is excluded for the same reason.
  - **Majority status** is judged in the bill's chamber of origin, known at filing. `dim_member.chamber` is the session's last value, which is wrong for a member who changed chamber mid-session (2023 Bagby; 2026 Jones filed 1 House and 15 Senate bills).
  - **Money-committee rereferral** counts a money committee only when it is not the bill's first stay in that chamber, so a House bill's first Senate referral to Finance and Appropriations is not a rereferral.
  - **Committee as of d.** The latest stay entered on or before d, if it has no exit dated on or before d and d is on or before its scheduled deadline (crossover in the origin chamber, else the committee deadline or scheduled adjournment). The backlog counts in-scope stays open by the same rule.
- **Forbidden columns** (`model/forbidden_columns.yaml`): the LIS status flags and last-action fields, LegiScan current-state fields, current titles and summaries, `introduced_title` (LIS only), every source and era column (D-44), label columns, realized calendar dates (now including the governor's deadline and the reconvened date), the whole-history columns of committee stays and fates, era-shaped identifiers (vote and committee ids, roll-call match columns, first-event columns), source ids and source wording (crosswalk committee ids and LIS session span, member ids, raw and normalized action text), the matched-roll-call counts and party splits, `days_until_resolution` (the leakage-test canary). `tests/test_feature_registry.py` checks the registry, the forbidden list and the table against each other, and that every source-shaped column of every table the spine or features read (33 columns in 9 tables) is on the list.
- **Live parity note.** 2027 events before History resumes are provisional (D-36): one per Bills.csv last-action change, so same-day counts can be lower than History will show, and a provisional row with unmatched wording has no event type. The source-parity tests (D-29) measure this; scoring day d after History covers d removes it once History lists the bill, but not for bills History does not list yet, as before day 1 (D-50).
- **Open audit items** (for the leakage tests and Phase 3; status after the next audit in D-49): a knowledge-time cutoff (`first_seen_utc`) for live replays of provisional events, with History fetch times from the archive; a per-era rate test for every counted event type (today the test only checks each type occurs in every era); the 2021 `phase` reads the realized reconvened date, which matters only once the gate opens (derive a scheduled one then); the gate test reads `dbt_project.yml`, so a build-time `--vars` override would get past it.

### D-47 The overlap check passed; the gate is open — decided 2026-12-20 (Phase 2, follows D-28)
- **How it is built.** `uv run python -m ingest.overlap_check` builds a second warehouse, `data/warehouse/overlap/overlap.duckdb`, with the dbt var `overlap_source: legiscan`. In it, 2023 and 2024 come from LegiScan; every other session, and all SQL from the shared schema on, is the same as the training build. Only the bill-fact bronze tables switch source (History, Bills, Sponsors, Vote, Summaries, Docket, Subdocket; `sql/macros/source_selection.sql`). Member, committee and LegiScan people tables are dimensions and stay shared. The DuckDB path comes from `BILL_ODDS_DB_PATH` (`sql/profiles.yml`), and `ingest/build_warehouse.py build_variant` refuses to write a variant into the training warehouse. The comparison reads both files and writes `reports/overlap_2023_2024.md`.
- **Result: all five D-28 criteria pass in both sessions** (thresholds unchanged):

  | Criterion | 2023 | 2024 |
  |---|---|---|
  | 1. In-scope sets | 2,060 = 2,060 | 2,280 = 2,280 |
  | 2. `enacted` agrees (>= 99.5%) | 100.00% | 99.96% (1 bill) |
  | 3. `terminal_class` agrees (>= 99%) | 100.00% | 99.96% (1 bill) |
  | 4. Milestone dates agree (>= 98%) | 100.00% of 3,980 | 99.98% of 4,432 (1 pair) |
  | 5. Base rates within 0.5 pts | 0.00 pts | 0.04 pts |

  The one disagreement is **2024 SB498**: LegiScan's history lacks the final "Approved by Governor-Chapter 843" (2024-05-17), after the House rejected the Governor's recommendation. A gap in LegiScan, not a mapping bug. A scan of the training warehouse found no 2016-2022 bill with the same pattern: every bill that passed both chambers and failed was vetoed, except 2022 SB591, a reviewed special-session case.
- **Diagnostics** (they do not decide the gate): same-day event order agrees on 99.98% / 99.99% of days; floor and committee tallies on 97.3% / 96.9% of all votes, resolutions included, and 99.63% / 99.58% of votes on in-scope bills (the report's figure; every in-scope mismatch falls on the bill's resolution day); the filing chief patron on 100%; every LIS patron resolves to a LegiScan person (D-25). Per-bill event counts differ only for types LegiScan never writes (impact statements, "amendments offered", already left out of the features, D-46) and for a few signature, veto and chapter rows on 1-74 bills.
- **The gate is open.** `include_legiscan_sessions: true` in `sql/dbt_project.yml`. The spine and features now cover 2016-2027: 1,157,173 rows, and every model and assertion passes. Prior rates read the two sessions before each row's session in every era, so 2016 and 2017 have none.
- **Feature parity (D-29)** uses the same two builds; its result is in D-48.

### D-48 Feature parity and the as-of replay tests — decided 2026-12-20 (Phase 2, D-29)
- **Source parity passes with no difference.** All 34 active features of `feat_bill_day`, computed from LegiScan in the overlap build (D-47), equal the LIS computation on **every** (bill, day) row of 2023 (90,712 rows) and 2024 (128,830). The spine rows are the same set in both builds. Floats are compared within 1e-9. The threshold (99%, D-29) did not need to be used. The table is in `reports/overlap_2023_2024.md`; `tests/test_leakage.py` asserts it.
  - Why there is no difference, given that 2024 SB498 has a different label: both builds resolve it on 2024-05-17 (an approval in LIS, the Governor's deadline in LegiScan), so its rows match.
  - The 31 + 40 in-scope votes whose tallies differ between the sources all fall on the bill's resolution day (mostly Senate incorporation votes whose tally LegiScan leaves out), when the spine has no row (D-46). In-scope tallies agree on 99.6% of votes.
- **As-of replay.** The dbt var `asof_date` rebuilds the warehouse as it stood at the end of a day d: `stg_history_unified` drops every action dated after d, and `dim_session` drops sessions that had not begun (July-December belong to the next session) and sets the replayed session's `data_through_date` to d, which makes it the "live" session of the label rules. `tests/test_leakage.py` compares each replay's feature rows on d with the full build: the same (bill, d) rows must exist and every active feature must be equal. This one test covers truncation invariance (no feature reads an event after d) and the prior aggregates (a replay on day 0 of session S holds only earlier sessions plus S's prefiled bills). Each replay also holds the earlier sessions in full, and every one of their rows must equal the full build's (added after the audit, D-49). It is a training/serving parity check only in part: it uses the final History rows dated on or before d, while live on d has History through d-1 or d-2 plus provisional events, and it fixes `data_through_date` at d, while the live build takes the latest event date (D-49, open items). *(Settled by D-50: a day is forecast only once History covers it, with the live build run at that `asof_date`, so the replay is the live code path.)*
- **A live bug it found.** DuckDB's `arg_max(x, key)` skips rows where x is NULL. When an open stay (no exit yet) and a closed stay began on the same day, the stay CTEs in `spine_bill_day` and `feat_bill_day` took the closed stay's exit, so a bill still in committee looked out of it. In the full history almost every stay has an exit, so only live data hits this (found on 2025 SB801 in the 2025-02-04 replay). Fixed with `arg_max_null`. `last_vote_margin` is now defined as the latest vote with a tally, with NULLs skipped both within and across days.
- **Canary.** The var `inject_canary` adds `days_until_resolution` (label resolution date minus d) to `feat_bill_day`. The test builds it into a full copy and a replay, and asserts the comparison flags it. That proves the truncation test can fail.
- **Blind spot.** The replay truncates the event log and the session list only. Inputs without a dated history are shared by both builds: the newest Bills.csv (introduction date, scope by title), the final LegiScan bills and sponsors (chief patron), member party per session, the calendar and the reviewed seeds. Post-d information flowing through them would pass the test; they are covered by the as-of classes in each model's header, the forbidden-column list and the SQL lint (D-49), and the leakage review.
- **A second label fix it found.** The 2022-03-25 replay dropped 45 bills that were continued to 2022 Special Session I: as of that day their label rule dated their death to the regular session's last action, so the replay called them dead while the full build kept them alive into the summer. `label_bill_outcome`'s live open-check now keeps a bill continued to a special session open until outcomes settle when the calendar has no adjournment for that special session (2022; 2021 has one). The flag is read only by the live open-check, so no closed-session label changed (fast suite and golden set unchanged).

### D-49 Leakage-audit fixes after the gate opened — decided 2026-12-20 (Phase 2)
The leakage audit of the opened gate, the source macros, the replay and the canary found **no blocker**. Three majors and eight minors, and what was done:
- **2021's schedule change (major, fixed).** 2021 has no committee deadline, so a second-chamber stay's deadline was the day-1 end, Feb 11. The Governor's proclamation of 2021-02-04 called Special Session I from Feb 10, and the session ran to Mar 1. With the day-1 date the spine treated every bill in a second-chamber committee as dead by rule on Feb 11 (643 rows on Feb 10, 162 on Feb 11), and later stays never opened. Now `config/session_calendar.yaml` records the revision (`schedule_revised_on` 2021-02-04, **verify**: the date of the AP report of the Governor's call, taken from its URL path because the page could not be read; as of d it can only be late, never early, since the news was public that day; `revised_adjournment` 2021-02-27, **estimated**: day 46, the usual length; see the source check below) and `dim_session` carries both.
  - The calendar features (`phase`, `days_to_adjournment`, `days_to_committee_deadline`, `frac_of_session`) read the revised end only from Feb 4 (macros `scheduled_end_as_of` and `scheduled_length_as_of`, `sql/macros/calendar.sql`).
  - The stay deadline uses the revised date outright. That is still as of d: a deadline is only read as "d is past it", and every day past the day-1 end comes after the revision was public.
  - Result: 643 / 645 / 644 rows on Feb 10-12; spine 1,159,971 rows (was 1,157,173), and 1,159,895 after the end moved to Feb 27 (below). Test: `test_2021_schedule_revision_is_read_only_once_public`.
- **`phase` and the realized reconvened date (closes D-46 open item 3).** No look-ahead: the reconvened session is the sixth Wednesday after adjournment, and the realized and scheduled values give different phases only on days after the realized adjournment, when the date was already fixed (2020: 04-22 is six Wednesdays after the realized 03-12; 2021: the difference falls after 03-01). Recorded in the registry.
- **Replay coverage (minor, fixed).** Each replay now also compares every row of the earlier sessions, so a feature that read a later session would fail on whole sessions, not only on the replay days. A tenth replay day, 2026-12-15 (the live 2027 prefile period), compares every 2016-2026 row and runs the live label path (review).
- **Name-only forbidden checks (minor, fixed).** `test_feature_sql_uses_forbidden_columns_only_where_reviewed` lints the spine and feature SQL for forbidden identifiers; 17 uses are allowed, each with its reason (bounds of the spine, compared with d only, earlier-session labels for priors, the gate filter, the canary).
- **Variant vars on the training warehouse (minor, fixed; closes the rest of D-46 open item 4).** `run_dbt` refuses `asof_date`, `overlap_source` other than `lis` and `inject_canary` when it writes to the training warehouse, and `build_variant` refuses that path, absolute or relative. A dbt artefact folder written under `sql/` by a relative path was removed; variant paths are now absolute.
- **Golden set (review).** Five rows added, 45 → 50, each checked against the whole history: a 2020 veto sustained (20201 HB119, the 2027 governor-stage analog, D-07); a conference report, then governor amendments rejected, then a veto after the reconvened session (20201 HB795); governor amendments rejected, then signed (20241 SB498); death after rereferral to a money committee (20251 HB2025); a committee substitute, enacted (20171 HB2397). Two paths have no real case, so no row: **law without the Governor's signature** (no History row in 2016-2026 says so) and **veto overridden** (none in 2016-2026, D-37.6). The label rules for both are in D-31 and D-37.
- **Forbidden columns in the model matrix.** Phase 2 checks the feature table, its inputs and the SQL. The same check on the Phase 3 model matrix (the columns actually passed to the model) moves to Phase 3, with the matrix builder (`model/forbidden_columns.yaml` header).
- **Revised 2021 end: no source confirmed, so `estimated` (owner, 2026-12-20).** The owner named two sources for a planned end of Mar 1 dated on or before 2021-02-04: the AP story in the Washington Times of 2021-02-04 ("Northam calls special session to extend legislature") and the Governor's February 2021 release. Neither could be read: the newspaper page refused automated access (HTTP 403) and the release URL returned 404. As the owner directed for that case, the revised end is marked **estimated**: it rests on the usual 46-day length, not on a document.
  - **Feb 27, not Mar 1 (final leakage audit).** The first version gave Mar 1 as "day 46, then the next weekday". Day 46 is Saturday Feb 27, and every odd-year session in the calendar adjourns on Saturday day 46 (2017-02-25, 2019-02-23, 2023-02-25, 2025-02-22). The extra step had no precedent and landed on the realized end, which is hindsight. So the estimate is now **2021-02-27**.
  - **Effect.** From Feb 4, `days_to_adjournment`, `days_to_committee_deadline`, `frac_of_session` (46 days) and `phase` read Feb 27. Second-chamber stays have a Feb 27 deadline, so 38 bills still in committee are dead by rule on Feb 27 and 28 (76 rows). All 38 were left in committee or died at the deadline on Mar 1, so none is a bill that moved later. The spine is 1,159,895 rows (was 1,159,971).
  - Correct the date if a dated source turns up (D-17). `schedule_revised_on` (Feb 4) is `verify`: its only support is the date in the AP story's URL, and as of d it can only be late, never early.
- **Open, for live scoring (Phase 3 and 5):**
  - *Live `data_through_date` (major) and knowledge time (major, D-46 open item 1).* **Decided by the owner on 2026-12-20, see D-50:** a day is forecast only once History covers it, so the live build runs the replay's code path with `asof_date` set to that day. Built in Phase 3.
  - *Adjournment day (minor).* A bill passed by its own chamber but not by both dies at adjournment in the labels, so training has no row that day, but the live open-check keeps it open on sine-die day. The obvious spine rule ("not enrolled by d") is wrong as of d: enrolment comes days after final passage (2023 SB1254 passed Feb 23, enrolled Mar 7), and it would drop 2,000-6,500 training rows per session. The as-of rule needs "passed both chambers by d" from the final-passage events; it goes with the live runner.
  - *Per-era event rates (minor, D-46 open item 2).* Still open: the test checks each counted type occurs in every era, not that per-bill rates agree between legacy and blob LIS.
  - *2026 informed two spine rules (process note).* The "Left in" lag and the reopened-bill rule were motivated by 2026 cases (16 of 21 reopened 2026 bills enacted). Neither rule reads a label and neither was tuned on an outcome, but the 2026 one-time test is not untouched by design. Both rules are now frozen; any new rule is motivated by 2025 or earlier.
  - *Untruncated inputs (minor).* The replay blind spot above. A review list of 2016-2022 bills whose chief patron was not a member of the chamber of origin that session would check LegiScan's `sponsor_order = 1`; the overlap check confirmed the filing patron only for 2023-2024.

### D-50 Knowledge time: a day is forecast only once History covers it — decided by owner 2026-12-20 (Phase 2 close)
The as-of replay (D-48) rebuilds day d from the final History rows dated on or before d. Live, on day d itself, History runs only through d-1 or d-2 (it updates nightly, D-23), and same-day actions exist only as provisional events (D-36). The leakage audit (D-46, D-49) asked which of two policies live scoring follows. **The owner chose the first:**
- **Forecast day d only once History covers d.** The live build sets `asof_date` to the latest date History covers, the same code path the replay test checks (D-48), so a live forecast is computed exactly as the training rows were. This also settles the audit's `data_through_date` point: a day with no actions (a weekend, the morning of day 0) still gets its rows, because `data_through_date` is the as-of date, not the latest event date.
- **No fetch-time cutoff.** No `first_seen_utc` filter is added to the features. The archive keeps recording each file's first-fetch time (D-34), for audit: it can show afterwards what was known when.
- **Consequences, for Phase 3.**
  - Forecasts trail the newest actions by the History lag, about a day. Provisional events dated after the as-of date are dropped by the same filter as in the replay.
  - **Provisional events on or before the as-of date need a new rule (final leakage audit, major; Phase 3).** Today `stg_lis_provisional_events` drops a provisional event only when it is dated on or before *that bill's* latest History event. Under D-50, History is complete through the as-of date C, so every provisional event that survives that test for a bill History holds is one History dates differently (a "Left in" recorded a day later) or does not record. Live rows would then carry events no training row has. The live build must drop provisional events dated on or before C for every bill History contains, keeping them only for bills History does not list yet. The replay test cannot see this today because the full build and the replay share the same provisional rows. The fix and its assertion (in an as-of build, no provisional row dated on or before `asof_date` for a bill with any History row) come with the live runner.
  - **"History covers d" is undefined before day 1 (final leakage audit, major; owner question).** Before day 1 the 2027 History holds only the 443 carryovers, last dated around 2026-11-17, and the Phase 0 survey found the History file had not been regenerated since July 2026 (D-23). If coverage means History's latest event date, the as-of date stays at about Nov 17 and there are **no day-0 launch forecasts** (2027-01-12). If coverage means History's nightly publication (its fetch or Last-Modified time), the new bills' filing, weekly and day-0 rows are built from provisional Bills.csv events only, while training prefile rows came from final History: event counts, days in stage, committee and subcommittee features can differ. **Decided by the owner on 2026-12-20: option (b).** "History covers d" means History was regenerated on or after d (its nightly publication), not that it holds an action dated d. So launch forecasts exist on 2027-01-12 and 01-13, and new bills' prefile and day-0 rows read provisional Bills.csv events until History lists them. Why: day-0 forecasts are the launch deadline; early bills have few actions, so provisional and History events barely differ then; and the gap lasts only until History lists the new bills, a day or two in. Option (a), coverage by History's latest event date, would have left no forecasts for new bills on launch day. **Check, for Phase 3:** once 2027 History lists the new bills, rebuild as of 2027-01-12 from History only, compare with the published day-0 features bill by bill, and publish how far they moved.
  - The live build must run with the SQL assertions on (`build_variant` skips them by default, for speed in tests), so invariant 9's fail-loud checks still stop a bad build; assertions that pin full-history facts need a tag so they can be excluded.
  - If History goes stale, no new day is forecast. Under D-23 and invariant 9, a stale History stops publishing with a visible "stale" notice. *(Corrected 2026-12-21, Phase 2B review: that check is not built yet. Nothing stops publishing on a stale file today, and the site's notice covers pipeline outages only. The check comes in Phase 5, before 2027-01-13; see D-52.)*
  - The live runner, and a test that builds with a last event two days old, come with Phase 3.

- **Amended by the owner, 2026-12-22 (Phase 3.9): how "History covers d" is read.** Option (b) above stands; these rules make it exact. Code: `model/asof.py`; values: `config/site.yaml` (`history_day_complete_hour_et`, `history_max_lag_days`).
  - **Last-Modified only.** The regeneration time is History.csv's `Last-Modified`, recorded with each fetch in `data/raw/_manifest.jsonl`. If the fetch has none, live scoring refuses. It never falls back to the fetch time, which would make a stale file look fresh.
  - **Of the file the warehouse holds.** That is the History version in bronze that the build reads (the latest by fetch time), matched by SHA-256 to its first successful (200) fetch. A newer download that was rejected or not yet loaded cannot move the date. The fetcher keeps the previous header when a response lacks one; that can only make the file look older.
  - **6 PM Eastern.** A file regenerated during the day does not cover that whole day. At or after 6 PM Eastern it covers that Eastern date; before 6 PM, only the day before. The 2027 file (Last-Modified 2026-07-30 01:00 UTC, 9 PM Eastern on Jul 29) covers 2026-07-29.
  - **Too old to be live.** Without an override, scoring refuses when the day History covers is more than 2 days before today, Eastern (`history_max_lag_days`; 1 is normal for a nightly file, 2 allows one missed night). Phase 5 reuses the value for the stale notice. On 2026-12-22 the rule gives 2026-07-29, 146 days old, so it refuses.
  - **Open risk (from the audit): late floor sessions.** The rule assumes a file regenerated after 6 PM holds all of that day's actions. The 2027 file was written at 9 PM Eastern. On crossover and the last days, floor sessions can run later. Actions entered after the regeneration would be in neither source that night: History lacks them, and the rule drops their provisional copies. They return the next night. A guard could set the covered day back when Bills.csv shows an event of that day first seen after Last-Modified. The 2025 data cannot measure this, because History is not versioned hourly. **Decided by the owner, 2026-12-22: build the guard in Phase 5.** On crossover day and on the last 3 days before adjournment (dates from `config/session_calendar.yaml`), if Bills.csv shows an action dated that day that was first seen after History's Last-Modified, the covered day goes back one. On other days the rule stays as written.
  - **`--as-of` override, dry run only.** It scores as of another day for review. The manifest records it (`as_of.override: true`, `publishable: false`) and the snapshot folder is marked `_override`, so it can never be published. History's own coverage still sets the provisional-events cut (dbt var `history_cover_date`), because History covers only the day it covers, whatever day a review is scored as of. Without this, the 2027 carryovers' fall "Left in" events (Nov 17, in Bills.csv only) would have been dropped, and 429 dead bills scored as open.

### D-51 Walking skeleton: Baseline 2, the web data contract, the writer and the site — decided 2026-12-20 (Phase 2B)
The thinnest end-to-end slice, from warehouse to web page, so later phases land on a site that already works and the launch has a fallback.

- **Baseline 2** (`model/baselines.py`, `model/priors/baseline2.csv`) is the empirical P(enacted | `current_stage`, `is_short_session`).
  - **Training sessions:** 2016-2025 (`config/splits.yaml`). 2026 is the test session (invariant 4). The overlap check had already passed (D-47), so the 2023-2025-only fallback was not needed.
  - **Unit:** a training bill counts once in each (stage, session length) cell it occupied on some forecast day. Bills, not bill-days, so a bill that sat for 60 days does not weigh 60 times as much; this is the scorecard's unit too (D-10).
  - **Smoothing:** additive with alpha = 1, p = (k + 1) / (n + 2). With cells of 4,053 to 12,010 bills it changes nothing visible; it only rules out 0% or 100%.
  - **Rates:** stage 0: 38.2% (60-day) and 42.9% (46-day); stage 1: 71.0% and 70.3%; stage 2: 79.1% and 77.3%; stage 3: 94.0% and 92.9%.
  - **Live use:** `model/score_live.py --model baseline2 --dry-run` scores every in-scope 2027 bill as of `dim_session.data_through_date`. The live stage is the highest milestone among events dated on or before that day, the same rule as the `current_stage` feature; a test checks they agree on every row of 2020-02-11 and 2025-02-04. Resolved bills get no probability. On 2026-12-20: 485 in-scope bills, 56 open (all stage 0, so 42.9%), 429 carryovers already failed (D-24).
  - **Must not serve after day 1 (owner, 2026-12-21).** The skeleton scorer scores as of `dim_session.data_through_date`, the latest event date, provisional Bills.csv events included. D-50 says to score as of History coverage (`asof_date`), so a provisional milestone could put a bill in a stage that training rows never saw that way. Before day 1 this changes nothing: every open bill is at stage 0. The Phase 3 live runner replaces this path **before 2027-01-13**. The baseline scorer must not publish forecasts after day 1 without it.
- **The contract.** Pydantic models in `model/web_contract.py` are the single source.
  - `scripts/gen_web_contracts.py` writes `contracts/web/{meta,status,bills_index,bill}.schema.json`, plus synthetic example payloads (made-up bills, no LIS text) in `contracts/web/examples/`. Its `--check` mode runs in pre-commit and in `tests/test_web_contract.py`.
  - The writer validates each payload twice: with the model, then against the committed schema (`jsonschema`, draft 2020-12).
  - The website's zod schemas (`web/src/lib/contract.ts`) are tested against the same files (`contract.test.ts`): same keys, required keys, nullability, enum values and bounds, and the examples must parse. Renaming one zod field fails 5 of the 13 tests (checked).
  - **Rules:** every key is always present (null, never missing); unknown keys are rejected; dates are Eastern calendar dates and timestamps are UTC with a Z.
  - **Display rules live in the contract:** p_law is strictly between 0 and 1. The tier is computed from the whole percentage the reader sees, rounded half-up as JavaScript's Math.round does, so a bill shown at 70% is always Likely. Resolved bills have p_law and tier null and an outcome object instead.
  - **Fields beyond the minimum:** `is_carryover` on index rows; `title_full`; `site` in meta (name, owner and contact from `config/site.yaml`, so the website hardcodes none of them, D-16). `updated_at` is the date of the bill's latest recorded action. `stage` is 0-4 (current_stage, plus 4 for enacted) with a neutral `stage_label`.
- **The writer** (`model/publish.py`) builds the whole `web/public/data/` tree in a staging folder, validates it, then swaps it in, so the site never reads a mix of two runs. A contract failure stops the publish before the swap; HB1299, a carryover with no introduced title, was caught this way and now falls back to its current title.
  - **Snapshot:** each run also writes a local D-09 snapshot, `data/_local/snapshots/<UTC time>/forecasts.csv.gz` (gzip with mtime 0, so the same rows give the same bytes), plus `manifest.json` with its SHA-256 and the previous manifest's hash. CI writes the real audit log in Phase 5 (invariant 5).
  - **File ages:** `status.json` takes each LIS file's age from the fetch manifest (`data/raw/_manifest.jsonl`, LIS records only). The status and check time come from the latest fetch, and Last-Modified from the latest fetch that recorded one.
  - **Staleness:** `stale_after_minutes` is 1,560 (a day plus two hours, for the daily schedule) in `config/site.yaml`. Phase 5 tightens it for hourly runs.
  - **Display only:** current titles, summaries and outcomes are LIS current-state fields. They are shown to readers and never used as features (invariant 1).
- **The site** (`web/`): Next.js 16.5.3 (App Router, TypeScript, Tailwind 4) on Node 24 LTS, which is pinned in `engines` and must match the Vercel project setting.
  - **Cache Components off:** the scaffold turns it on, but it makes data reads dynamic by default and does not support `dynamicParams`. Classic static generation is simpler to explain for a site rebuilt from files on every run.
  - **Next's agent files off:** `agentRules: false` and `experimental.agentUpgrade: false`, so `next dev` does not write instruction files into the repo.
  - **Fonts:** system font stack, so nothing is downloaded at build or page load.
  - **Home page:** the server renders the top 100 bills by chance, so the text arrives before any JavaScript. The browser then fetches the full `bills/index.json`, a static file the CDN caches, for search, the chamber and stage filters, and sorting. Sending every row inside the HTML made the home page 256 KB (31 KB gzipped) at 485 bills and would grow with the session.
  - **Bill page:** the headline probability with its tier written out, or the outcome for a resolved bill. Also the stage, patrons with party as text, committee, next hearing, latest action, last updated, the official summary, and the LIS link (`https://lis.virginia.gov/bill-details/<session>/<bill>`, which answered 200).
  - **Accessibility basics:** a skip link, visible focus, a label on every control, a table caption, and a live result count.
  - **Tests:** 8 Playwright smoke tests (`npm run test:e2e`) at 390 and 1280 px.
- **Bill pages render on demand.** Measured `next build` times on the owner's Mac:

  | | Real data, 485 bills | Scale test, 3,500 bills, all static | Scale test, 3,500 bills, on demand (chosen) |
  |---|---|---|---|
  | `next build` wall time | 2.5 s (2.8 s all static) | 10.7 s | 2.5 s |
  | Pages prerendered | 103 | 3,503 | 103 |
  | Server output (`.next/server/app`) | 4.8 MB, 551 files | 146 MB, 17,551 files | 5.5 MB, 551 files |
  | Data (`public/data`) | 2.2 MB, 488 files | 18 MB, 3,503 files | 18 MB, 3,503 files |
  | Largest page | home: 119 KB HTML (15 KB gzipped); bill pages up to 26 KB | home 128 KB | home 128 KB |
  | `bills/index.json` | 154 KB | 1.1 MB (145 KB gzipped) | same |

  - **Scale data:** the scale test cloned the real bill files under 3,500 new numbers (2,300 HB, 1,200 SB; 2023-2026 had 2,060-2,362 in-scope bills), with 120-point trajectories as a late-session worst case. The generator was a throwaway script and is not kept.
  - **Why:** build time is no problem anywhere. The output size is: Vercel caps CLI uploads on the Hobby plan at 15,000 files and 100 MB. Its docs state those caps for "source files" without saying whether a prebuilt upload counts, while the `--prebuilt` docs advise `--archive` "to avoid hitting upload limits". At launch size, full static output would break both caps under the strict reading, so bill pages render on demand instead.
  - **How:** `dynamicParams = true` and `revalidate = false`. The build prerenders the 100 bills the home page shows first, and every other bill page renders on its first visit (45 ms locally, then 1 ms from cache). Each pipeline run is a new deployment carrying its own data, so a page never needs refreshing within one deployment. `outputFileTracingIncludes` ships `public/data/**/*.json` with the bill-page function, and all 3,503 files were traced in the scale test.
  - **Path safety:** the bill number from the URL must match `^(HB|SB)[1-9][0-9]*$` before it becomes a file path. Unknown and malformed numbers return 404, and `..%2F..%2Fpackage` was checked.
  - **Known build warning:** Turbopack warns that `data.ts`'s computed file path "matches N files". It is expected (those files must ship), and `turbopack.ignoreIssue` did not silence it in `next build`, so it is left visible.
- **Open items found by the measurements.**
  - **JavaScript:** each page ships about 175 KB of gzipped JavaScript, above the web rules' ~150 KB target. It is the React and Next.js runtime (the bill page has no client component, and no zod reaches the browser). The HTML is server-rendered, so the text does not wait for it. Phase 4 measures LCP and looks at trimming it.
  - **Search index:** at launch size `bills/index.json` is 145 KB gzipped, fetched after the page renders. Phase 4 may publish a slimmer index for search.
  - **On-demand rendering on Hobby:** it uses function invocations and ISR writes, which have Hobby quotas. The deploy-only-when-data-changed rule (the deploy workflow, next in Phase 2B) keeps rewrites down. Phase 5 checks the quotas against hourly deploys.
  - **Preview deployments:** they cannot build until `web/public/data/` exists, because data.ts fails loudly when it is missing and the data is not in git (D-03). The deploy workflow decides how previews get data, or whether previews stay off until then.

### D-52 The deploy pipeline, the archive in R2, and freshness — decided 2026-12-21 (Phase 2B; R2 now chosen by the owner)
- **Why CI needs the archive.** A GitHub Actions run starts from an empty checkout. A warehouse built from a fresh 2027 fetch alone fails: 6 of 59 models read LegiScan history tables that are not there (checked in a scratch copy). Two more things depend on the archive: Phase 3 features read earlier sessions, and D-36 builds 2027 events from every hourly `Bills.csv` version, of which a fresh fetch sees only the newest. **The owner chose to set up the D-04 bucket now** (2026-12-21), over re-downloading all history in every run or keeping an encrypted copy in the Actions cache (which fork pull requests can read).
- **The archive in the bucket** (`ingest/archive_sync.py`, `pull`, `push`, `status`):
  - **What is synced:** `data/raw/_manifest.jsonl` and every file its lines name: 92 files, 202.5 MB on 2026-12-21. `validated/` is rebuilt from the archive, and the Phase 0 recon folders are not pipeline input.
  - **Keys:** the same as `data/raw/` (D-04). Every upload is a conditional PUT (`If-None-Match: *`, evaluated atomically by R2), so nothing is ever overwritten.
  - **Manifest segments.** Two machines append to the manifest: the Mac's hourly job (D-34.1) and CI. A single `_manifest.jsonl` object would be overwritten on every push, and two pushes at once would lose one side's lines. Each push therefore uploads the lines the bucket lacks as a new write-once segment, `_manifest/<UTC stamp>__<sha12>.jsonl`. The manifest is the union of all segments. Lines are canonical JSON, so the union is a set union, and the merged file is sorted by `fetched_at_utc`, the order `fetch.last_entry` relies on.
  - **Integrity:** a pulled file must match its manifest SHA-256, and a manifest line whose file is in neither place stops the pull (invariant 9). In CI, `pull --expect-archive` fails on an empty bucket rather than let `--backfill` download all of history again.
  - **Who fetches:** both machines pull before fetching and push after, so a conditional GET starts from the other side's newest version. The Mac's hourly job (`scripts/hourly_archive.sh`) syncs when R2 credentials are in `~/.config/bill-odds/r2.env`, outside the repo; without them it archives locally as before.
  - **Race:** the Mac runs at minute 7 and CI at minute 23. If both archived the same new LIS version before either pushed, bronze would hold two parts with the same content. Provisional events de-duplicate on (bill, chamber, date, text), so the forecasts would not change. Phase 5 moves the hourly job to CI, leaving a single writer.
  - **Evidence:**
    - A scratch copy holding only the manifest and its 92 files went through `ingest.run --backfill` (30 s), then 2027 bronze, `build_warehouse` (PASS=59, 73 s) and `score_live`. Its scores file is **byte-identical** to the Mac's (as of 2026-12-21: 502 bills, 73 open).
    - The real archive pushed to an in-memory bucket and pulled into an empty folder gave back the same manifest byte for byte, with all 92 files. A second push uploads nothing.
  - **Library:** `boto3` (S3 API, region `auto`, checksums only where required).
- **The deploy gate** (`model/deploy_gate.py`). The site's content is decided by three things: the commit, the set of archived versions, and the Eastern calendar date (`publish` lists hearings from today on). `data_through_date` comes from events, not the clock (D-37.4). The gate hashes those three.
  - **Gate:** a run whose fingerprint has a marker `_deploys/<fingerprint>.json` in the bucket stops before building. The marker is written only after a successful deploy, so a failed deploy is retried next run. A second run with unchanged LIS data therefore exits early, and a new day or a new commit always deploys. `--force` (a dispatch input) overrides it.
  - **Freshness on the daily schedule:** every scheduled run is a new day, so the site is redeployed daily and "Updated" never ages past a day because of the gate. Phase 5 revisits this for hourly runs.
- **The workflow** (`.github/workflows/pipeline.yml`).
  - **Triggers:** `workflow_dispatch` (input `force_deploy`) and the cron `23 11 * * *`.
  - **Limits:** concurrency group `pipeline` with no cancelling, `permissions: contents: read`, a 30-minute timeout, and every action pinned to a full commit SHA: checkout v7.0.1, setup-uv v10.4.2 (uv 0.13.15), setup-node v7.2.0. Vercel CLI 69.7.0.
  - **Steps:**
    1. check the secrets, naming any that are missing;
    2. `uv sync --frozen`;
    3. `archive_sync pull --expect-archive`;
    4. `ingest.run --backfill` (offline: every closed file is archived already);
    5. `ingest.run --live --legiscan-sessions 20271`;
    6. `archive_sync push`, which runs even if a later step fails;
    7. the gate;
    8. build the warehouse, then `score_live --dry-run`, then `publish`;
    9. `npm ci && npm test`;
    10. `vercel pull`, `vercel build --prod`, `vercel deploy --prebuilt --prod`, all from the repo root;
    11. record the deploy marker.
  - **Secret scoping:** each secret goes only to the steps that use it, never to `npm ci` or `vercel build`, which run third-party install scripts.
  - **Snapshots:** `score_live --dry-run` and the local snapshot directory are kept, because the CI audit log (invariant 5) is Phase 5's job.
- **`vercel.json` is `web/vercel.json`**, with `{"git": {"deploymentEnabled": {"main": false}}}`. Vercel reads project configuration from the project's Root Directory, which is `web`. Its docs do not spell out this case, but every monorepo example puts `vercel.json` in the app folder. Commits to `main` then never start a Git build, while other branches keep the default. The dashboard's "Ignored Build Step: Don't build anything" stays on until previews can get data (D-51 open item).
- **Freshness.** The site is static, so the data's age is worked out in the reader's browser from `status.json` (`generated_at_utc`, `stale_after_minutes` = 1,560).
  - **Home page:** "Updated N minutes ago" (`web/src/lib/freshness.ts`; minutes, then hours, then days from 48 hours).
  - **Every page:** an amber notice that starts with the word "Notice:" once the data passes the threshold. The server HTML shows the absolute time, and a once-every-30-seconds clock (`useSyncExternalStore`) replaces it after hydration.
  - **Tests:** Vitest for the wording and the threshold, and Playwright with a fixed browser clock for fresh and stale.
  - **Gap: the notice measures the pipeline's age, not the data's (Phase 2B review; owner decision 2026-12-21).**
    - `generated_at_utc` is the run time, and the gate redeploys every day, so the notice appears only when the pipeline stops.
    - A stale LIS file does not trigger it. On 2026-12-21 the live `status.json` showed History.csv 208,923 minutes old (not regenerated since about July 2026, D-23), with no notice.
    - D-23's rule, that a stale file stops publishing and opens a GitHub issue, is not built. The workflow has `contents: read` only, so it cannot open issues.
    - **Phase 5, before 2027-01-13:** a per-file freshness check before publish that fails the run on a stale file; a recorded pre-session exemption for History until day 1; and a step that opens a GitHub issue on failure (`issues: write` on that step's job only).
- **Scoring date.** The skeleton scorer does not follow D-50 yet, and must not serve after day 1. Phase 3 replaces it before 2027-01-13; see D-51, "Must not serve after day 1".
- **Optional, not done: a bucket lock.** Write-once is enforced by the clients' conditional PUT, while the R2 token can also overwrite and delete. An R2 bucket lock rule on the archive keys would protect against a leaked token. The owner chose to skip it for now (2026-12-21).
- **Fixes from the Phase 2B review (2026-12-21).**
  - **Eastern dates:** `model.publish.eastern_date` uses `America/New_York`, not a fixed UTC-5, so the date is right under daylight time (from 2027-03-14). The hearings list and the deploy gate share it, and a test pins 04:30 UTC on 2027-07-01 to July 1.
  - **Stage 4 label:** "Became law", not "Signed into law", because a bill also becomes law without the governor's signature or by override.
  - **Site and project description:** "Calibrated" removed. No evaluation exists yet (invariant 4), and an e2e test checks the description.
  - **Contract shape test:** compares each string's `format`. A negative test shows that loosening a date to a plain string fails, and it was checked to fail without the change.
  - **Score errors:** an open bill in a cell with no rate raises `NoRateError` naming the bill, instead of a bare `KeyError`.
  - **Gate test:** `--force` now asserts `deploy=true reason=forced`.
  - **Citations:** public files cite D-52, not build-step numbers.
- **Test fixes found on the way.**
  - `npm test` had been failing one suite since Phase 2B: Vitest also loaded the Playwright file. `web/vitest.config.ts` now leaves `e2e/` to Playwright.
  - The chamber-filter e2e check read the table once without waiting, and failed intermittently while the deferred search caught up. It now polls, with the same checks.

### D-53 Warehouse hardening: checks only, no value changed — decided 2026-12-21 (Phase 2H)
Before the model is built on it, the warehouse gets five guards. Each was shown to fail once on purpose. None changes a value.
- **Proof that nothing changed.** Both builds read one frozen copy of the bronze archive (158 files), so hourly fetches could not move the comparison. The "before" build is the code at d6e08f4; the "after" build is the final working tree. Every table and view of the warehouse was hashed: 36 relations, models and seeds, 9,017,495 rows, by column names and types plus all rows in `ORDER BY ALL`. All 36 hashes are identical. Why: everything added is a test, a contract or a reviewed list. The only SQL edit is one `config()` line in `feat_bill_day.sql`, and contracts declare the types and column order the models already had. The build now has 64 nodes: the 59 before plus the 5 unit tests. `test_warehouse_builds_identically_twice` now hashes every table and view the same way, not 5 samples.
- **1. Pattern overlaps (`tests/test_action_overlaps.py`).** Coverage was already enforced by `sql/tests/unmapped_actions.sql`, but overlap was not, and the first match by `priority` wins: "Substitute agreed to" once took 3,369 floor passages (D-35).
  - Measured 2026-12-21 on 6,825 distinct warehouse strings: 3,866 match more than one pattern; 1,564 match patterns that disagree on event type (67 priority combinations); 25 strings fall in 2 combinations that disagree on milestone or terminal class, both resolved correctly ("Read third time and passed / defeated").
  - The committed vocabulary `docs/recon/action_strings.csv`, a derived file with no raw data, adds one more combination: an unmarked 2024 "Acts of Assembly Chapter text reprinted (CHAP<N>)" matches 1140 (`chapter_text`, M4, enacted) ahead of 1540 (`chapter_text_reprinted`).
  - **Owner-approved (2026-12-21): 1140 over 1540 on an unmarked reprint.** A reprint row with a G marker already counts as `chapter_text` (M4, enacted) in every era, and an unmarked row is treated the same way, although 1540's note says a reprint is "not terminal by itself". Unmarked governor rows are the new-LIS form, so a 2027 reprint becomes an enactment event on the reprint day. The label class and date do not move: the outcome is dated by the first event of its final run. **The owner reviewed and approved all 68 combinations, this one included: a reprint only follows a chapter, so treating it as enacted is correct.**
  - `tests/fixtures/action_pattern_overlaps.csv` lists all 68 combinations with the winner, each member's outcome, the fields that differ and one example. The 3 label-changing rows come first, for the owner's review.
  - The test fails on a combination missing from the list, a changed winner or members, or (on the local warehouse) a listed combination that no longer occurs. It runs on the committed strings everywhere, CI included, and on every warehouse string locally. The matcher is `scripts/recon/action_vocab.py` (`matching_patterns`), which `tests/test_labels.py` already holds equal to the SQL. Regenerate with `scripts/gen_action_overlaps.py` and review the diff.
  - Patterns that never win, all kept:
    - 1150 (law without signature) and 1180 (veto overridden) match no string: no bill took those paths, and the unit tests below cover their labels;
    - 240 ("Subcommittee recommends no action") matches no string;
    - 120 is shadowed by 110 (same event type);
    - 350 is shadowed by 340 (`committee_tabled` over `tabled`, listed);
    - 1270 wins only on one committed string absent from the warehouse.
- **2. dbt unit tests (`sql/models/labels/labels.yml`).** They cover label paths no real bill has taken and run in every `dbt build`, before `label_bill_outcome`:
  - a veto overridden by both chambers at the reconvened session, then a chapter → enacted, `veto_overridden` (D-37.6);
  - law without the governor's signature → enacted (D-01; the D-49 golden-set gap);
  - stricken at the patron's request before any referral → failed that day, `origin_chamber`;
  - a live bill incorporated into a survivor still open, and the same pair after the survivor is passed by indefinitely → `incorporated` both times (survivor open, then failed), `policy_enacted` 0 at the end.
  - Variant builds run them too (they exclude only data tests).
- **`policy_enacted` before the survivor resolves: decided by the owner (2026-12-21), built in Phase 3.**
  - **The problem.** In the live session, a bill incorporated into a survivor that is still open gets `policy_enacted = 0` at once. Once the scorecard grades the secondary target, a live 0 that later became 1 would change a published grade (invariant 5). A survivor continued to the next session and enacted there also stays 0 (rare, D-24).
  - **Decision.** `policy_enacted` is NULL while the survivor is unresolved. For now it covers incorporation only, not bills identical to an enacted one (D-01, amended).
  - **Status.** The hardening commits left the model unchanged. Phase 3's first commit makes the change:
    - `label_bill_outcome.sql`: NULL while the bill is open, or it is incorporated and its survivor is open;
    - a new assertion in `sql/tests/label_bill_outcome.sql`: NULL exactly in those cases;
    - the unit test `incorporated_into_a_bill_that_is_still_open` expects NULL for both bills.
    - **Effect.** A full rebuild on the frozen bronze copy hashes all 36 relations the same as before (9,017,495 rows): no bill today is incorporated into a bill that is still open (2027 has 73 open bills and no incorporation yet), so no table changes.
- **3. Enforced contracts.** `label_bill_outcome`, `feat_bill_day` and the four marts (`mart_topic_velocity` is a view) declare every column's type, in the order built, with a one-line description (`labels.yml`, `features.yml`, `marts.yml`). A retyped, renamed, added or dropped column now stops the build and names the column. The canary build adds two leaky columns on purpose, so `feat_bill_day.sql` switches its contract off when `inject_canary` is true. Staging and core models have no contract.
- **4. Column lineage (`tests/test_lineage.py`, `model/allowed_source_columns.yaml`).** The test compiles the dbt project afresh (about 5 seconds, into a scratch folder against an empty database), so it never reads stale SQL. sqlglot (pinned 30.41.0, dev dependency) then walks each of the 37 columns of `feat_bill_day` back through every model.
  - **Raw columns.** The walk finds 58: 34 bronze, 10 config and 14 seed. None is a LIS status flag, chapter id, current title or summary (`model/forbidden_columns.yaml` gains the raw LIS names `bill_description` and `summary_text`). The 8 Bills.csv `last_*_action` fields are read only by `stg_lis_provisional_events` (D-36). Each entry records the model that reads it and why it is safe as of day d.
  - **Label columns.** A second walk stops at the label models and lists, per label column and reading model, the exact features it reaches:
    - the spine's `resolution_date`, which ends a bill's rows and reaches 16 calendar and stay features through `snapshot_date`;
    - `enacted`, `is_killed` and `is_no_vote_death` behind the three prior rates, from earlier sessions only.
    - The raw walk cannot see a feature computed from the current bill's own label, because its raw columns are all allowed already. The label walk can. Found by the leakage audit.
  - **When it fails.** On a new column, a new reader, a label column reaching a new feature, or a stale entry; also when a lineage leaf names a column it cannot place (today every unplaced leaf is a constant or `count(*)`).
  - **Demos.** Permanent tests run on in-memory copies of the compiled SQL:
    - `passed AS introduction_date` in `dim_bill`;
    - a feature computed as `resolution_date - snapshot_date` from the current bill's label;
    - an unplaceable column.
  - **Limits.** Lineage sees the columns inside selected expressions, window PARTITION BY and ORDER BY included. It misses columns used only in JOIN or ASOF conditions, WHERE, HAVING, QUALIFY, GROUP BY, IN subqueries or named WINDOW clauses. One such filter-only input today is the current title, which decides `dim_bill.is_in_scope` (budget bills) and so filters the bills some features count. The as-of replays cover these paths. Column types come from the local warehouse, so the test skips where there is none.
- **5. Corrections.** LegiScan's free tier is 10,000 queries a month, not 30,000 (legiscan.com/legiscan, checked 2026-12-21). D-20, D-28, `docs/RECON.md` (whose text-backfill estimate becomes three months, not two) and `ingest/legiscan.py` are corrected. The backfill's roughly 12 queries are far inside either figure.

### D-54 The evaluation frame and the three baselines — decided 2026-12-21 (Phase 3)
- **Splits (`model/splits.py`, D-05, D-06).** The rolling-origin folds 2019-2025 each train on every session from 2016 up to the year before.
  - **Test session.** `fold_frame`, the one function that reads forecast rows and labels for fitting or scoring, refuses 2026 and the live 2027. `one_time_test_fold` alone opens 2026; it refuses once `test_run_logged` is true. A test fails if any module other than `model/splits.py` and the future `model/evaluate.py` names it or the flag that lets a frame include 2026.
  - **Sources.** `config/splits.yaml` gains `lis_first_session: 2023`. `fold_frame` checks `dim_bill.source` for every session up to the latest one asked for, not only the frame's own: the prior-rate features read earlier sessions' labels (D-46). So the LegiScan copy of 2023-2024 (overlap check only, D-28) stops any frame, even one of 2025 alone; tests plant one to prove it. Each fold carries `label_source`; folds 2019-2022 are reported as LegiScan-sourced.
  - **Not features.** A frame carries keys, checkpoint flags and labels next to the features; `KEY_COLUMNS`, `CHECKPOINT_FLAGS` and `LABEL_COLUMNS` name them, so no model fits on them.
  - **Preprocessing.** Anything fitted is fitted on a fold's training frame only; for the baselines, their rate tables.
- **Checkpoints (D-10, made exact).** Each counts only bills open then (forecast rows exist only while open, D-46). The flags come from the registered calendar features, so the scheduled end as known on the day is defined once (`sql/macros/calendar.sql`), never the realized end (D-43):
  - `at_filing`: each bill's first forecast row;
  - `launch`: `session_day = 0`, the day before day 1;
  - `crossover_eve`: `days_to_crossover = 1`, the data behind the forecast published on crossover morning;
  - `adjournment_eve`: `days_to_adjournment = 1`. 2021's end was revised on Feb 4 to Feb 27, so its eve is Feb 26; 2020's is Mar 6 (scheduled Mar 7, realized Mar 12). Tests check both.
  - A checkpoint flagged on two dates in one session stops the frame. That could happen only if a revision came after the old eve; which eve counts would then need a decision.
  - Bills scored per fold (2019-2025): at filing 983-2,826; at launch 713-1,962; crossover eve 867-1,975; adjournment eve 575-1,116.
- **Baselines (`model/baselines.py`).** Rate tables fitted per fold on its training sessions, without recency weights (those belong to the real models, D-07). Each bill counts once in a cell, never once per day.
  - **B1** is the share of training bills enacted among bills with forecast rows (in-scope carryovers resolved before day 1 are never forecast, D-24). One rate at every checkpoint, by definition.
  - **B2** is P(enacted | current_stage, is_short_session). **B3** is P(enacted | current_stage, patron_is_majority, patron_matches_governor_party, unified_government).
  - **At each checkpoint, B2 and B3 count the training bills open at that checkpoint** (found by the leakage audit). The first version pooled every bill ever in a cell, which is the wrong population late in a session. Most bills leave stage 0 quickly, but those still there on crossover eve nearly all die. The pooled stage-0 rate made 2025's B2 worse than B1 at crossover eve.
  - **Smoothing: imaginary bills at a prior rate, (k + 2 prior) / (n + 2).**
    - Pooled B1 and B2 use Laplace (prior 0.5).
    - A pooled B3 cell uses its stage's pooled rate.
    - At a checkpoint, a B2 cell's prior is the cell's pooled rate. A B3 cell's prior is its stage's rate at the same checkpoint, which in turn has the stage's pooled rate as its prior.
    - So a regime never seen at a checkpoint gets its stage's rate there. Examples: every 2020 bill (no unified government before 2020), and in 2022 two new House cells, majority patrons of the governor's party in a divided government and minority patrons of the other party. The report counts such bills (`n_unseen_cell`).
  - **Baseline 2 for the live skeleton** (`--fit`, D-51) is the pooled table from the same code. `model/priors/baseline2.csv` is byte-identical.
- **Scores** (`model/metrics.py`, `reports/backtest/baselines.md` and `.csv`, written by `--backtest` and checked byte for byte by a test): Brier score, log loss and AUC per fold, checkpoint and baseline, then the mean over folds with the Brier skill score against B1. The bootstrap intervals, ECE and reliability diagrams come with `model/evaluate.py`.
- **Results** (mean Brier over the 7 folds; lower is better):

  | Checkpoint | B1 | B2 | B3 |
  |---|---:|---:|---:|
  | at filing | 0.2464 | 0.2464 | 0.2404 |
  | launch | 0.2485 | 0.2479 | 0.2430 |
  | crossover eve | 0.2674 | 0.1351 | 0.1324 |
  | adjournment eve | 0.3419 | 0.0916 | 0.0875 |

  - **Early checkpoints.** At filing and launch nearly every bill is at stage 0, so B2 is B1 in all but name. B3's regime cells help a little (Brier skill 0.02) and lose to B1 at filing in the 2020, 2022 and 2023 folds. This is where a real model has the most to add.
  - **Late checkpoints.** On adjournment eve most open bills await the governor's action or final votes (base rate 0.78-0.97), so stage does most of the work. 2024 and 2025 are the hardest years (B3 Brier 0.18 and 0.17), when the governor vetoed 201 and 195 bills, against 0-49 a year in 2016-2023 (`label_bill_outcome.is_vetoed`). That is the governor stage D-08 models separately.
- **Row weights for the stage models: decided by the owner (2026-12-22), option (a).**
  - **The problem** (leakage audit). The first plan gave each (bill, stage model, current stage) a total weight of 1, each row getting 1 ÷ that bill's rows at that stage. That count depends on when the bill leaves the stage, which is future information. Weighted fitting then estimates E[wY | X] / E[w | X], not P(Y | X), whenever the length of a stay relates to the outcome given X_t, and it does: stalled bills die. Live scoring weighs every open bill-day the same.
  - **Decision.** Every bill-day row gets equal weight, times the session recency weight (D-07). No weight may depend on a bill's future. The stage models (D-55) add the test `test_row_weight_unchanged_when_future_rows_removed`.
  - **Bills, not rows.** Bill-days from one bill are not independent, so every bootstrap resamples whole bills (in companion clusters, D-10), never rows, and every report gives the number of bills next to the number of rows.
- **2026 figures in config: decided by the owner (2026-12-22).** The 2026 governor-stage comments (vetoes, amendments, approvals) are deleted from `config/political_context.yaml`, not moved. D-06 discloses what was seen of 2026, and D-08 is amended: the governor model is chosen on the 2019-2025 folds only.
- **Noted, not changed (from the same audit).** `patron_is_majority` uses the session's majority on prefile days before control was settled (2018: a tied House seat decided by lot on 2018-01-04; 2022: recounts into December 2021). The effect is small, and 2027 has no such case. To check in the stage-model feature review (D-55).

### D-55 Stage models, calibration and explanations — decided 2026-12-22 (Phase 3); owner's answers applied 2026-12-22
Every choice below was made on the 2019-2025 backtest folds by mean out-of-fold stage log loss. None reads 2026. Because the choices and the reported scores use the same folds, and two rules were set after the scores were seen (the governor-stage rule, D-08, and the 0.0005 minimum gain below), the backtest scores are somewhat optimistic; the 2026 test is the unbiased estimate.
- **Stage models** (`model/train.py`, `model/selected_config.json`, `reports/backtest/model_selection.md`). Mean stage log loss, given as blend vs logistic / LightGBM:
  - **One rule for every stage** (`choose` in `model/train.py`): the lowest mean among logistic, LightGBM and their blend, so the blend is used only when it beats both; a tie goes to the single model.
  - **Every stage is the blend** (the average of the two models' log-odds): P1 0.5238 vs 0.5325 / 0.5286; P2 0.2882 vs 0.2901 / 0.2935; P3 0.3929 vs 0.4067 / 0.3930; P4 0.1767 vs 0.1814 / 0.1831.
  - **P4** was logistic under D-08 as first written. The owner amended D-08 so P4 follows the same rule (see D-08). Its blend is better than logistic in 4 of 7 folds, including both unified-government folds (2020: 0.085 vs 0.114; 2021: 0.0069 vs 0.0093), and better than both models in 3 (2021, 2023, 2025). In 2020 LightGBM alone was best (0.075).
- **Search sizes.**
  - **Logistic:** C in {0.0001, 0.001, 0.01, 0.1, 1} × half-life in {1, 2, 4, 8, none}. The grid started at {0.01, 0.1, 1} and was widened while its smallest C kept winning; the winner, 0.001, is now inside the grid.
  - **LightGBM:** 30 configurations per stage drawn with a fixed seed, the best one under each half-life, one with congestion, and 4 one step past the grid's edges (`--kind tree-edge`). That is at most 40 per stage, and P1 used all 40.
  - **Settings:** deterministic, 8 threads; early stopping on the last training session.
- **Half-lives:** P1 1 session, P2 4, P3 and P4 none (all sessions equal).
- **Committee congestion** (backlog ÷ max(1, days to the applicable deadline)) is a function of active features of the same row (`committee_backlog_as_of_d`, `days_to_crossover`, `days_to_committee_deadline`, `current_stage`), computed by `model/matrix.py` `add_congestion` for history and live alike.
  - **Registered as `derived`** (owner, 2026-12-22): a new status in `model/feature_registry.yaml` for a feature that is not a column of `feat_bill_day` but a function of active ones. `tests/test_feature_registry.py` checks that every input is active, that the named function exists, that the name is not forbidden and not a table column, and that the models' optional inputs are exactly the derived features; `model/matrix.py` refuses an unregistered one. `docs/DATA_DICTIONARY.md` gains a generated "Model features" section listing the active and derived features.
  - **Minimum gain** (owner, 2026-12-22): an optional feature is kept only when it lowers mean stage log loss by at least 0.0005 against the best configuration without it (`MIN_OPTIONAL_GAIN`, `keep_optional`). Smaller gains are within the noise of seven folds. The threshold was set after the per-stage gains were seen; it changes only P4's logistic model, by 0.00001.
  - **Kept:** logistic P1 (0.5369 → 0.5325, gain 0.0044) and P2 (0.2920 → 0.2901, gain 0.0019).
  - **Dropped:** logistic P4 (gain 0.00001, under the minimum; kept before the rule), logistic P3 (0.4067 → 0.4077) and every LightGBM model (P1 0.5286 → 0.5358, P2 0.2935 → 0.2940, P3 0.3930 → 0.3962, P4 0.1831 → 0.1936).
- **No monotone constraints.** No direction is certain for every stage under every regime. P4, the natural candidate, was logistic when the tree search ran, so a constraint on the LightGBM half of the P4 blend was not tried; open for a later version.
- **Grid edges.** The chosen trees still sit on an edge of the widened grid (P1 feature fraction 0.4, P4 7 leaves). The owner kept the limit of 40 configurations per stage, so the grid was not widened again.
- **Calibration** (`model/calibrate.py`).
  - Per stage and for the headline, Platt and isotonic were compared with no map. Each fold's map was fitted on earlier folds only, and 2019 stays unmapped.
  - No map won anywhere, so none is applied and the funnel needs no reconciliation (numbers: `reports/backtest/summary.md`, "Calibration choices").
  - **No more calibrators for v1.0** (owner, 2026-12-22). The reliability bins outside their Wilson intervals, most at the early checkpoints, are a known limitation listed in the model card and the summary.
  - Published probabilities are clipped to [0.005, 0.995].
- **Bootstrap unit:** companion clusters of whole bills (`dim_bill.companion_group_id`, D-42; a bill with no companion is its own cluster). 1,000 resamples for metrics, 200 for odds ratios.
- **Explanations** (`model/explain.py`, `model/explanations.yaml`).
  - 12 factor groups. A group's effect is P minus P with the group's log-odds push removed from every remaining stage, measured before the published clip.
  - **Committee workload is its own group** (owner, 2026-12-22): `committee_backlog_as_of_d` and `committee_congestion` left the committee group, so a push from a crowded committee is explained by its open bills and days left, not by its kill rate. The patron sentence stays as it is.
  - The page shows the top 3 groups up and the top 3 down, each at least 0.05 points. Pushes are exact Shapley values (LightGBM's built-in TreeSHAP; coefficient × (x - mean) for logistic regression).
  - **No `shap` package** (a change to the stack's SHAP entry): LightGBM's `pred_contrib` computes the same TreeSHAP values, and logistic Shapley values are exact in closed form, so the package adds nothing.
  - Reviewed on 20 random 2025 backtest bills. 2027 explanations are reviewed only after the 2026 test is logged (owner, 2026-12-22), because 2027 prior-rate inputs are built from 2026 outcomes (D-46).
- **Result** (`reports/backtest/summary.md`). On average over the seven folds, the staged model beats B3 at every checkpoint. Brier skill: 0.061 at filing, 0.068 at launch, 0.265 at crossover eve, 0.228 at adjournment eve; all intervals are above 0.
  - **Not in every fold.** In fold 2020, the first unified-government session, it lost to B3 at filing, at launch and on adjournment eve (Brier 0.2560 vs 0.2535, 0.2553 vs 0.2517, 0.0462 vs 0.0290), and it under-forecast majority-party bills by 16-18 points. 2021 did not repeat this. It also lost narrowly in fold 2022 on adjournment eve (0.0608 vs 0.0597).
  - **Regime risk is disclosed, not modeled** (owner, 2026-12-22). The model card and the summary must always say "on average over the seven folds" next to "beats B3 at every checkpoint".
- **Known limitations** (owner, 2026-12-22, in the model card): early-checkpoint calibration bins; no nested selection (each fold's configuration chosen on earlier folds only), so the selection optimism is not measured; LightGBM early stopping scores unweighted log loss while the fits use the D-54 row weights.
- **Kept as they are** (owner, 2026-12-22): libomp via the DYLD wrapper on this Mac (no Homebrew), the LightGBM limit of 40 configurations per stage, and the dependencies scikit-learn 1.10.0, LightGBM 4.7.0, NumPy 2.5.5 and SciPy 1.18.1.

## Log
_(Append dated entries here: decision ID, change, reason, who approved.)_
- 2026-12-14 · D-05 · Filled in from Phase 0: LIS has no files before 2023; Options A and B recorded; owner to choose. · Phase 0 recon
- 2026-12-14 · D-21, D-22, D-23, D-26 · New decisions from Phase 0 evidence (docs/RECON.md). · Phase 0 recon
- 2026-12-14 · D-24, D-25 · Proposed, awaiting owner. · Phase 0 recon
- 2026-12-14 · D-23 · Point 3 changed on owner review: a stale History is a freshness failure like any other and stops publishing; no exemption for the provisional path. · owner
- 2026-12-14 · D-24 · Counts restated as HB/SB (429) with the 443/431/434 reconciliation; `is_carryover` defined by presence in the odd-year file, not the `Carried_over` flag. · Phase 0 review
- 2026-12-14 · D-27 · New: outcome is the final state; reversed continuances and special-session continuations. · Phase 0 review
- 2026-12-14 · D-17 · `config/session_calendar.yaml`: 2016-2026 dates added from DLS calendars and History; 20251/20261 entries moved from `verify` to `official` where History confirms them; 20271 estimates unchanged. · Phase 0 recon
- 2026-12-17 · D-05 · Option B chosen: LegiScan datasets for 2016-2022 (with 2021 and 2022 Special Session I), gated by a 2023-2024 overlap check. `config/splits.yaml` keeps 2016 and folds 2019-2025. · owner
- 2026-12-17 · D-24 · Approved as proposed; added a check of the 2017, 2019 and 2021 carryover rounds from LegiScan. · owner
- 2026-12-17 · D-25 · Narrowed: 2016-2022 party comes from LegiScan, the person key is LegiScan `people_id`; the source for 2023-2027 stays an owner question. · follows D-05
- 2026-12-17 · D-21, D-23 · RECON risks 4 (use legacy for 2024) and 2 (archive hourly blob fetches now; a stale History stops publishing) approved as written. · owner
- 2026-12-17 · D-28, D-29, D-30, D-31, D-32 · New: LegiScan ingestion and overlap gate; the feature-source rule; parsing; label details; vote ids. They record RECON risks 5-8 as recommended and approved, plus what Option B requires. · owner approved risks 2-8; details chosen in planning
- 2026-12-17 · D-27 · Point 4 note: the 2022 special-session join is now needed. · follows D-05
- 2026-12-17 · D-25 · Decided: LegiScan party for every session, 2016-2027. Members.csv has no party column, so the requested cross-check against it was replaced by three checks: identity against Members.csv, party totals against `config/political_context.yaml`, and party changes and gaps. Mismatches are listed in RECON; corrections go in a reviewed override seed. D-28 note: 2027 people records become a weekly live input. · owner (the substitute checks were chosen in planning)
- 2026-12-17 · D-01, D-07 · Approved as proposed; no extra weight on 2026. · owner
- 2026-12-17 · D-04 · Cloudflare R2: private, write-once, a token limited to the bucket, an alert at 8 GB. · owner (details chosen in planning)
- 2026-12-17 · D-11 · dbt-duckdb, with the project in `sql/`; the `ingest.build_warehouse` commands are kept as a wrapper. · owner (layout chosen in planning)
- 2026-12-17 · D-16, D-26 · Domain `manasniranjan.dev`, site `billodds.manasniranjan.dev`, owner named publicly, contact egv7pq@virginia.edu. New `config/site.yaml`; the recon User-Agent reads the contact from it. · owner
- 2026-12-17 · D-25 · Party is verified by a 10-member spot-check against the official rosters (owner), replacing the three checks; the roster side is in RECON. The majority-party build check is kept pending the owner's word. · owner
- 2026-12-17 · D-24 · Approval confirmed again (already recorded). · owner
- 2026-12-17 · D-25 · Owner keeps both party checks: the 10-member roster spot-check (2027) and the majority-party build check (2016-2027). · owner
- 2026-12-17 · D-33 · New: Phase 1 ingestion details (sessions ingested, LegiScan name mapping, Sponsors repair in both eras, generated-then-frozen contracts, bronze typing, log redaction, early CLI). · Phase 1
- 2026-12-17 · D-34 · New: hourly archive on launchd, run lock, bronze parts named by archive file, live versions kept for six files, failed-version handling, new CLI options. · Phase 1
- 2026-12-17 · D-34 · Review fixes: guard reads staged bytes and recognises vote files by shape; rebuild never empties a partition; superseded failed versions are never re-validated; versioned sessions fixed in `VERSIONED_SESSIONS`; failure notification; LegiScan per-session fetch; late start of the hourly archive recorded. Prompt-section citations in public files replaced by decision numbers. · Phase 1 review
- 2026-12-18 · D-35, D-36, D-37, D-38 · New: one event log (2021 and 2022 special sessions merged; seed gains `priority` and `not_pattern`; floor-passage misclassification fixed), provisional live events, label rules as built, the warehouse runner. `config/excluded_bills.yaml`: 2027 HB1600 and SB900 added. · Phase 2
- 2026-12-18 · D-24 · Counted from the warehouse: carryovers into 2017 (220), 2019 (186) and 2021 (365) all failed at the fall deadline (2019: 184 left in committee, 2 passed by indefinitely). None survived, so D-24 stands. · Phase 2
- 2026-12-18 · D-37 · Leakage-audit fixes: open only in the live session and only once the data passes the deadline; governor-amended bills wait for the reconvened session; "Left in" never dated before the bill's earlier actions; future-dated provisional events fail the build; Leakage headers list hindsight and era columns. The remaining audit items are open for later Phase 2 steps. · Phase 2 audit
- 2026-12-18 · D-39, D-40, D-41, D-42 · New: members, crosswalk and party (LegiScan people for 2025 and 2026 fetched for D-25; vote-weighted majority check; one sourced gap-fill override, Vasquez Luna), committees and money committees, votes and roll-call matching, patrons, versions, dockets, introduced title, companions. `config/excluded_bills.yaml`: 20161 HB9999 (test record). `docs/RECON.md`: LegiScan side of the party spot-check filled in, with no mismatch. · Phase 2
- 2026-12-19 · D-43, D-25, D-39, D-40, D-42 · Owner answers to the Phase 2 questions: leadership roles and `is_by_request` dropped from v1 (roles a v1.1 idea); Speaker `H0000` party rows for 2023 and 2024; D-25 amended so overrides may fill gaps, each with a source; carried-forward members flagged; companions on title; House Finance a money committee, with the reason. `config/session_calendar.yaml`: 2021 Special Session I adjournment 2021-03-01, governor deadline 03-31 (estimated), reconvened sourced to History; 2020 adjournment 03-12. Golden fixture 20201 SB364 re-dated to 2020-03-12. · owner
- 2026-12-19 · D-43, D-31, D-37 · Leakage-audit follow-ups: realized calendar dates are labels-only; "Left in" dated to the latest deadline the bill had not passed, else the day recorded (24 dates moved, no class change); special-session branch skips enrolled bills; live member party is a warning. · Phase 2 audit
- 2026-12-19 · D-44 · Reviewed history corrections: the 8 2021 bills LegiScan left at Enrolled are 2021 Regular Session Chapters 1-8 (LIS website, one URL each), applied as verbatim history rows through the normal pipeline; 2021 enacted 551 → 559 = passed both chambers. Scan of 2016-2022: no other enrolled bill without governor action. · owner
- 2026-12-20 · D-24 · Corrected: two carryovers survived a fall deadline (2019 SB208 and SB944, reported in the 2018 interim, passed by indefinitely 2019-01-29). They stay ordinary training rows; D-24 returns to the owner before Phase 3. `docs/RECON.md` updated. · Phase 2
- 2026-12-20 · D-45, D-46 · New: committee stays and committee fates, the four BI marts, the point-in-time spine (rows stop the day before resolution), 34 active and 23 excluded features with the registry and the forbidden-column list, the overlap-check gate as a dbt var (LIS sessions only until it passes). `config/session_calendar.yaml`: `scheduled_adjournment` for 2020 (03-07) and 2021 (02-11). · Phase 2
- 2026-12-20 · D-46 · Leakage-audit fixes: spine drops days on which a bill is dead by rule or between a terminal event and its reopening; open live carryovers kept; floor amendments out of counts; unpaired vote record lines out; priors over a fixed two-session window; `patron_prior_bills` excluded; majority judged in the chamber of origin; rereferral defined per chamber; forbidden list extended. Remaining items listed under D-46. · Phase 2 audit
- 2026-12-20 · D-24 · Correction approved: 2019 SB208 and SB944 survived the fall deadline, stay as training rows and start on day 0 in the spine; D-24 otherwise stands. · owner
- 2026-12-20 · D-45, D-46 · The topic mart stays empty: no topic source exists for 2025-2027 (noted in the data dictionary). Forbidden list extended to every source-shaped column of the feature inputs (crosswalk and member ids, action text, matched roll-call columns), with a warehouse test; spine bound re-checked (0 rows on or after resolution, 1,157,173 with the gate open). · owner request
- 2026-12-20 · D-47 · New: the 2023-2024 overlap check (`ingest/overlap_check.py`, `reports/overlap_2023_2024.md`) passes all five D-28 criteria; one disagreement (2024 SB498, a LegiScan gap). Gate opened: `include_legiscan_sessions: true`; spine and features cover 2016-2027 (1,157,173 rows). · Phase 2
- 2026-12-20 · D-48 · New: source parity 100% on all 34 features (2023-2024); as-of replay var `asof_date` and canary var `inject_canary` for the leakage tests; `arg_max` → `arg_max_null` in the stay CTEs (a live-only bug the replay found); `last_vote_margin` skips votes without a tally. · Phase 2
- 2026-12-20 · D-48, D-49 · Leakage audit after the gate opened: no blocker. Fixed: 2021 schedule revision read as of d (`config/session_calendar.yaml` `schedule_revised_on` 2021-02-04 and `revised_adjournment` 2021-03-01, verify), spine 1,159,971 rows; replays compare earlier sessions in full; SQL lint for forbidden names; variant vars refused on the training warehouse; special-session bills open until outcomes settle in the live open-check (found by the 2022-03-25 replay). D-46 open items 3 and 4 closed; live `data_through_date`, knowledge time and the adjournment-day rule open for Phase 3. · Phase 2 audit
- 2026-12-20 · D-49 · 2021 `revised_adjournment` (03-01) marked estimated: neither owner-named source (Washington Times AP story of 2021-02-04, HTTP 403; Governor's February 2021 release, HTTP 404) could be read, so no dated source confirms a planned Mar 1 end. Effect on features stated in D-49. · owner
- 2026-12-20 · D-24 · Correction approved again at the close of Phase 2; no further answer needed before Phase 3. · owner
- 2026-12-20 · D-50 · New: a day is forecast only once History covers it (live `asof_date` = History's coverage date); first-fetch times kept for audit, no fetch-time cutoff. Closes the D-46/D-49 knowledge-time and live `data_through_date` items. · owner
- 2026-12-20 · D-49, D-46, D-48 · Final review fixes: 2021 `schedule_revised_on` marked verify (its only source is the date in the AP story's URL; as of d it can only be late); D-46 `is_carryover` reason aligned with the registry; D-48 points to D-50. · Phase 2 review
- 2026-12-20 · D-50, D-43, D-46 · Final leakage audit (no blocker): two live-path majors recorded under D-50 for Phase 3 (provisional events on or before the as-of date; "History covers d" undefined before day 1, an owner question); D-43.9 and the D-46 live-parity note corrected. · Phase 2 audit
- 2026-12-20 · D-49 · Final leakage audit minors: 2021 revised end 03-01 → 02-27 (day 46; Mar 1 was the realized end, hindsight), 38 bills dead by rule two days earlier, spine 1,159,895; `dim_session` assertions for the revision; SQL lint counts each allowed use and forbids the revision columns outside the calendar macro, with a negative test; a second canary (`patron_bills_later_sessions`, the patron's bills in every later session) proves the earlier-session comparison can fail (a first version read only the next session, which every replay holds, and its test failed); `asof_date` comments say replay and live (D-50). · Phase 2 audit
- 2026-12-20 · D-50 · Launch-day coverage: option (b), "History covers d" means History was regenerated on or after d, so new bills get day-0 forecasts from provisional events until History lists them; a History-only rebuild of 2027-01-12 will be compared and published in Phase 3. · owner
- 2026-12-20 · D-51 · New: Baseline 2 (2016-2025, bills per cell, alpha 1), the pydantic-first web contract with generated schemas and a zod shape test, the staging-swap writer with a local hash-chained snapshot, the Next.js 16.5.3 site, and the build measurements: bill pages render on demand because full static output at launch size (146 MB, 17,551 files) would break Vercel Hobby's CLI upload caps. · Phase 2B
- 2026-12-21 · D-52 · New: CI gets the archive from the D-04 R2 bucket (write-once objects, manifest as write-once segments, SHA-256 checks; the Mac's hourly job syncs too), a deploy gate on (commit, archived versions, Eastern date), `.github/workflows/pipeline.yml`, `web/vercel.json`, and the freshness line and stale notice. R2 now rather than per-run downloads or an encrypted Actions cache. · owner (R2), Phase 2B
- 2026-12-21 · D-50, D-51, D-52 · Phase 2B review: D-50's "already stops publishing" corrected (not built); D-52 records that the stale notice covers pipeline outages only, with the per-file freshness check, the History exemption and the issue step due in Phase 5 before 2027-01-13; D-51 and D-52 record that the baseline scorer must not serve after day 1, with the D-50 live runner due in Phase 3 before 2027-01-13; bucket lock optional, skipped; minor fixes (America/New_York, "Became law", no "Calibrated", format in the contract test, NoRateError, gate force test, D-52 cited instead of build-step numbers). · owner
- 2026-12-21 · D-53 · Hardening, checks only: pattern-overlap test with a reviewed list of 68 combinations (3 change labels), 5 dbt unit tests for label paths no bill has taken, enforced contracts on the outcome label, the features and the four marts, a sqlglot column-lineage test with 58 reviewed raw columns and 4 reviewed label-column uses; every warehouse hash unchanged (36 relations). LegiScan free tier corrected to 10,000 a month (D-20, D-28, RECON). Seven dates in D-50 to D-52 and the log, written as 2026-12-22 (UTC), corrected to 2026-12-21 (Eastern, the project's display zone). · owner reviewed and approved all 68 overlap combinations, 1140 over 1540 included (a reprint only follows a chapter); owner decided `policy_enacted` is NULL while a survivor is unresolved, incorporation only for now (D-01; built first in Phase 3)
- 2026-12-21 · D-43 · Owner spot-check of the 10 sample labels against the LIS bill pages: all 10 match. 20201 SB364's last action is "Tabled in Rules" on 2020-02-27; its resolution date 2020-03-12 is the realized 2020 adjournment, as intended (implicit death at the deadline). · owner
- 2026-12-21 · D-01, D-53 · Built: `policy_enacted` is NULL while the bill or the survivor it was incorporated into is open (incorporation only). New build assertion; the unit test expects NULL. Rebuild on frozen bronze: all 36 relations hash the same. · owner decision, built
- 2026-12-21 · D-54 · New: the folds and the test-session guard (`model/splits.py`, `lis_first_session` in `config/splits.yaml`, a source check over every session up to the frame's), the four checkpoints made exact from the calendar features (2021's adjournment eve is Feb 26), and B1-B3 scored on the seven folds at every checkpoint, B2 and B3 fitted on the bills open at the same checkpoint (`reports/backtest/baselines.md`). Baseline 2's committed table is unchanged. The leakage audit's row-weight question went to the owner.
- 2026-12-22 · D-54 · Owner: stage-model rows get equal weight per bill-day times the session recency weight, never a weight that depends on a bill's future; bootstraps resample whole bills, never rows, and reports give bills next to rows. · owner
- 2026-12-22 · D-06, D-08, D-54 · Owner: the 2026 governor-stage comments are deleted from `config/political_context.yaml`; D-06 discloses that aggregate 2026 outcomes were seen in the Phase 0 checks (quoted in D-08 and `docs/RECON.md`) and that no model, baseline or tuning step has read 2026; until the test is logged no modeling choice may cite 2026 outcomes, and D-08's governor model is chosen on the 2019-2025 folds only. · owner
- 2026-12-22 · D-55 · New: stage models (blend for P1-P3, logistic for P4 under D-08), half-lives, the congestion feature where it helps, no calibration map, explanations. Chosen on folds 2019-2025; 2026 not read. Awaiting owner review.
- 2026-12-22 · D-08, D-55 · Owner's answers, applied: P4 follows the P1-P3 rule and is the blend (decided after seeing the backtest, before the 2026 test); optional features need a gain of at least 0.0005 (P4 logistic drops congestion); `derived` registry status for `committee_congestion`, with schema tests and a data dictionary section; committee workload is its own explanation group; no more calibrators; regime risk disclosed, not modeled; 2027 explanations reviewed after the 2026 test; known limitations listed (early bins, no nested selection, unweighted early stopping); DYLD wrapper, the 40-configuration limit and the dependencies kept. Reselected and rescored on 2019-2025; 2026 not read. · owner
- 2026-12-22 · D-50, D-56, D-57, D-58 · New: D-56, the live scorer (dry run); D-50 amended (Last-Modified of the loaded file, 6 PM Eastern, 2-day staleness refusal, `--as-of` dry-run override). Owner decisions: D-57 option b (no deadline death at adjournment while a bill waits to be enrolled; the 2025-03-02 parity case xfail until built); D-58 option B with A as fallback, built in Phase 5; late floor sessions: on crossover day and the last 3 days before adjournment the covered day goes back one when Bills.csv shows an action of that day first seen after History's Last-Modified, built in Phase 5; a new "awaiting official record" status with no probability for bills past a deadline with no LIS record yet and for enrolled bills past the governor's deadline with no recorded action (never "failed"), added to the contract and site together in Phase 4. · owner

### D-56 The live scorer (candidate, dry run) — decided 2026-12-22 (Phase 3.9)
`python -m model.score_live --model candidate --dry-run [--as-of YYYY-MM-DD]` scores the live session the way v1.0 will, writing only to `data/_local/live/`. The `baseline2` path that the daily pipeline runs is unchanged: its output is byte-identical to the committed code's.
- **Model (owner):** the committed configuration (D-55) fitted on 2016-2025, with recency counted back from 2026. That is exactly the model the one-time test scored. Phase 7 refits through 2026 for v1.0. `model_version` is `candidate-<commit>`, with `-dirty` for an uncommitted tree.
  - `explain.fit_chain` now fits no calibrator when every choice is `none` (D-55), so it no longer reads the backtest's out-of-fold cache. Its output is the same: a `none` calibrator ignores its data. The cache now refuses anyway, because `config/splits.yaml` changed when the test was logged. Rerunning `model.evaluate --backtest` or `model.train` needs that directory moved aside first.
- **As-of build:** the warehouse rebuilt as of the as-of day (D-50 as amended) into `data/_local/live/asof.duckdb`, with every SQL assertion on except those tagged `full_history`.
  - **New D-50 rule in `stg_lis_provisional_events`:** in an as-of build, a bill History lists keeps only provisional events after the day History covers. It has a new assertion (`sql/tests/stg_history_unified.sql`).
  - **Tagged `full_history`:** the two label checks that hold only after the fall carryover deadline, "continued in an odd year" and "odd-year carryover survived" (D-24), now in `sql/tests/label_bill_outcome_full_history.sql`.
  - **Scoped in as-of builds:** the referential checks of `fact_bill_version` and `fact_docket` cover only sessions that had begun by the as-of day. The training build runs them unchanged.
- **One feature path:** `splits.live_frame` uses the training reader's SELECT (`_ROW_COLUMNS`) of the same table, then `matrix.add_congestion`.
  - **Parity, fast test:** on the training warehouse, live rows equal training rows.
  - **Parity, slow test:** a live build as of 2025-02-04 gives exactly the training rows of that day, 1,069 rows, and the same predictions. The same test on 2025-03-02 fails (D-57).
- **Which row is scored:** before day 1, each open bill's latest forecast row. The spine samples the prefile period: filing day, every 7th day back from day 0, and day 0. So no feature is computed on a day training never had. From day 1, only the as-of day's row.
  - A bill open by its record but with no row that day is dead by rule (the spine drops it). It gets status `past_deadline` and no probability, and the web step refuses, because the contract has no status for it (open for Phase 4/5).
  - A bill with no event by the as-of day did not exist yet and is left out.
- **Outputs:**
  - `snapshots/<UTC time>[_override]/forecasts.csv.gz` with the 3.9 columns plus `delta_24h`;
  - `stage_drivers.json` with p1-p4 and the top drivers (the web contract keeps them reserved, owner);
  - a manifest with the row count, SHA-256, the previous manifest's SHA-256, the commit, the LIS file hashes, the training-data fingerprint, the configuration hash and package versions;
  - the web tree in `web/data/`.

  The web tree is validated first and the snapshot is written last, so a failed run leaves no snapshot. A snapshot is never overwritten.
- **`delta_24h`:** against a snapshot of the previous as-of day, the one generated nearest to 24 hours before. After a missed night there is none, so the field is empty, never a two-day change labelled 24 hours.
- **Hardening after the leakage audit (2026-12-22).** The audit found no look-ahead leak. These fixes followed:
  - The published P(law) is the function the one-time test scored: each stage clipped to [0.005, 0.995], then the product. The explanation module clipped only the product; on the review run the change is at most 0.3 points.
  - Override runs write their snapshots, chain and web tree under `data/_local/live/override/`, apart from runs by the rule. No local run says `publishable: true`, and the dry-run guard sits in the scorer, not only on the command line.
  - `live_frame` runs the same source check as the training reader.
  - The chain cache key includes the code that fits and applies the models.
- **Status `past_deadline` stops the web step on deadline days (audit; open for Phase 4/5).** As of crossover day, the label still has an unpassed bill open (the deadline day is live) while the spine has already dropped it. Its "Left in" is recorded the next day: about 260 bills in 2025. The committee deadline works the same way. Rows still match training, but the web step refuses, so there would be no forecast on those days. Fix candidates: give the label the spine's dead-by-rule test (a label change, so it is the owner's call with D-57), or give the contract a status for "past a deadline, not yet recorded".
- **Decided by the owner, 2026-12-22: a new status, "awaiting official record", with no probability.** A bill past a deadline that LIS has not yet recorded as dead gets it. So does an enrolled bill past the governor's deadline with no recorded governor action (the D-57 live-only cousin): it is never called failed, because a bill the governor does not act on becomes law without a signature. The status goes into the web contract and the site together, in Phase 4. Until then the web step keeps refusing `past_deadline`.

### D-57 Bills enrolled after adjournment: live and training disagree — decided by owner 2026-12-22: option b (found 2026-12-22 by the 3.9 parity test)
- **What.** LIS often records "Enrolled" days after adjournment (2025 HB1549: passed both chambers by Feb 18, adjournment Feb 22, enrolled Mar 7, chapter Mar 24).
  - **As of a day in that gap,** the label applies the adjournment deadline and calls the bill failed, and the spine stops its rows the day before adjournment.
  - **The full build** knows the enrollment came, so it keeps the rows and labels the bill enacted.
  - As of 2025-03-02, 406 bills at stage 2 were affected: 315 enacted later, 91 failed later.
- **Size (an upper bound).** In the 2016-2025 training rows, 24,258 rows (2.4% of 1,019,122) fall on or after adjournment at stage 2 or below, the rows this can affect: 35-435 bills a session, mostly in the 1-2 weeks after adjournment (2022 runs to Jul 27, through its special session).
- **Why it matters.**
  - **Training:** rows exist only because the future (enrollment) is known, which D-46 rules out: training and live must see the same rows.
  - **Live, 2027:** for a week or two after adjournment (about Feb 27), hundreds of bills that passed both chambers would show as failed.
  - **The 2026 test:** its scored checkpoints are all on or before adjournment eve, so its scored rows are unaffected; its training rows include these.
- **Options, for the owner:**
  - a. Treat "passed both chambers" (the second chamber's passage, or a conference report adopted by both) as reaching M3, the same as enrollment.
  - b. Do not date a deadline death at adjournment while a bill has passed both chambers and is waiting to be enrolled.
  - c. Drop these rows from training as well.

  Each changes training rows and therefore the backtest, so any fix is a new configuration, evaluated on 2019-2025 only (invariant 4). Until the fix is built, the 2025-03-02 slow parity case is marked `xfail(strict=True, reason="D-57")`.
- **Decided by the owner, 2026-12-22: option b.** The rule for day d uses only events dated on or before d, and the label and the training rows both follow it. Bills that pass both chambers and are never enrolled need a fixed cut-off. The governor-deadline cousin gets the "awaiting official record" status (D-56).
- **Live-only cousin (audit).** If LIS posts governor actions after the governor's deadline late, an enrolled bill is failed by the as-of label for those days. The 2025 replay cannot show this.

### D-58 Launch day without a regenerated History — decided by owner 2026-12-22: B, with A as fallback; built in Phase 5 (written 2026-12-22)
**The situation.** 2027 History.csv was last regenerated on 2026-07-30 (it covers 2026-07-29). If LIS has not regenerated it by Jan 12-13, 2027, the D-50 rule refuses: the newest covered day would be months old. Then there are no candidate forecasts for day 0 (Jan 12) or day 1 (Jan 13). The `baseline2` skeleton must not serve after day 1 (D-51). Bills.csv, which carries the provisional events, updates hourly.
- **A. Hold.** Publish no new forecasts until History is regenerated; the site shows the stale notice (invariant 9). Simple and exactly as specified, but there may be no launch on the planned day.
- **B. Score new bills from Bills.csv while History lists none of the open bills.** D-50 option (b) already lets new bills read provisional events until History lists them. This would let a fresh Bills.csv set the as-of day when every open bill is one History does not list (before day 1, the open bills are all new prefiled bills; the carryovers are resolved).
  - **Guards:** refuse if History lists any open bill, if Bills.csv's Last-Modified is missing or more than `history_max_lag_days` old, or after a fixed cut-off (for example day 3). Every payload is labeled "provisional data", and the D-50 check (rebuild from History once it lists the bills, and publish how far the forecasts moved) runs.
  - **Risk:** provisional events see only each chamber's latest action per hourly version, so a bill with several actions in an hour loses some. Before day 1 most bills have one or two events, so the gap is small.
- **C. Publish the baseline, labeled.** B2 or B3 by stage (before day 1, one rate for every bill, or one per regime cell), labeled as a simple baseline until History is regenerated. It carries little information and needs D-51's day-1 rule relaxed.
- **Recommendation: B, with A as its fallback.** It is the only option that launches with real forecasts. It follows D-50(b)'s own reasoning, it is limited to the days and bills where History has nothing to add, and it fails safe to A when Bills.csv is stale too. Decide before Phase 5 builds the schedule.
- **Decided by the owner, 2026-12-22: B, with A as the fallback, built in Phase 5, not now.** Nothing is built in Phase 3.
