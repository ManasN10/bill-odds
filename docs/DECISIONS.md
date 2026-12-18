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
- **Test run log:** _(the evaluation script appends here)_

### D-07 Political regime handling — decided by owner 2026-12-17 (approved as proposed)
- **Replaces** the first draft's fixed 5x weight on 2026 for the governor stage.
- **Regime features:** `unified_government`, `patron_matches_governor_party`, `patron_is_majority`, and interactions such as `party_line_final_vote × unified_government`.
- **Recency:** exponential recency weights whose half-life is tuned on the backtest folds.
- **Why:** 2026 is not the first unified session. 2020–2021 (Northam with a Democratic House and Senate) are the closest analog to 2027. A tuned half-life is defensible in an interview; "5x" is not.
- **Override:** the owner can still require extra weight on 2026; if so, record the number and the reason here.
- **Owner decision (2026-12-17): approved as written.** No override was requested, so 2026 gets no extra weight beyond the tuned recency half-life.

### D-08 Governor-stage model — decided, revisit after the backtest
Vetoes are rare under unified government: 4 in 2020, none in 2021 Special Session I, 31 in 2026 out of about 1,156 bills. So the governor stage defaults to an L2-regularized logistic regression with regime interactions. LightGBM must beat it on backtest log loss to replace it.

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
Official LIS summaries come from `Summaries.csv`. When full text is needed, it comes from LegiScan's API (CC BY 4.0; the free tier allows 30,000 queries a month) with attribution. Bill text is not fetched through the LIS API, whose terms are personal use only.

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
- **Query budget.** One list call plus one download per session: about 12 queries for the whole backfill, against a free tier of 30,000 a month. A dataset is downloaded again only when its hash changes.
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
