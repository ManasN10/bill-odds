# Decision log

Each decision has an ID that code comments and prompts can cite. **Owner** means the owner must approve or choose before the phase that depends on it; until then the default applies. When a decision changes, keep the old text, add the date and the reason, and update the affected config.

## Open questions for the owner (answer before Phase 1)
1. **Contact identity.** Which email goes in the crawler User-Agent and on the site? Will the site name you publicly?
2. **Domain.** Buy a domain (about $10–15 a year)? It is needed for email deliverability (SPF, DKIM, DMARC) and makes the site look credible. See D-16.
3. **Raw archive.** Use Cloudflare R2 (free tier) or a private GitHub repo? See D-04.
4. **Labels.** Approve D-01: incorporated bills count as "not enacted" on the headline forecast, with a separate "policy enacted" view.
5. **Regime handling.** Approve D-07, which replaces the fixed 5x weight on 2026.
6. **dbt.** Plain SQL files or dbt? See D-11.
7. **Historical range.** LIS has no files before 2023 (see D-05). Register a free LegiScan API key for a 2016-2022 backfill (Option B), or train on 2023-2025 only (Option A)?
8. **Member party source.** LIS files carry no party codes (D-25). Use LegiScan people records or a hand-built member seed?
9. **Odd-year carryovers.** Approve D-24: carryovers that died at the fall deadline are shown as resolved and excluded from training rows.

---

### D-01 Forecast target and outcome labels — owner, proposed
- **Headline question:** "Will this bill number become law?" `enacted = 1` when the bill receives a chapter number. That covers a governor's signature, becoming law without a signature, a veto override, and governor amendments that were accepted.
- **Terminal classes:** `enacted`, `failed` (killed or PBI'd, left in committee at a deadline, stricken, defeated on the floor, veto sustained), `incorporated` (with `incorporated_into`), and `continued` (even years only).
- **Primary metric target:** `incorporated` counts as 0. The UI labels such bills "Incorporated into HB n" and links to the surviving bill, and the page explains that the content may still become law.
- **Secondary target `policy_enacted`:** enacted, or incorporated into (or identical to) a bill that was enacted. It is reported on the scorecard next to the primary target.
- **Why not drop incorporated bills from scoring, as the first draft proposed:** a bill is known to be incorporated only after the fact. Removing bills from the scoring denominator because of how they ended is selection on the outcome, and it would make the scorecard look better than the forecasts were. The "excluding incorporated" view is still published, labeled as a sensitivity analysis.

### D-02 Scope — owner, proposed
HB and SB only. Excluded: resolutions (HJ, HR, SJ, SR), because most are commendations that always pass, and budget bills, detected by the title "Budget Bill" plus `config/excluded_bills.yaml`. Carryovers from 2026 are included and flagged; the scorecard reports them separately as well as in the total. Excluded bills stay in the warehouse with an `excluded_reason`: we filter, we don't delete.

### D-03 Hosting and deployment — decided
- **Hosting:** Vercel Hobby, which is for personal, non-commercial use only, so the site must not run ads or sell anything.
- **Deploys:** GitHub Actions builds and deploys with the Vercel CLI (`vercel build --prod`, then `vercel deploy --prebuilt --prod`). Vercel's automatic deploys of `main` are turned off in `vercel.json`; pull-request previews stay on.
- **Data:** generated forecast JSON is not committed to git. Committing about 3,000 changing JSON files every hour would bloat the repo by gigabytes over a session.
- **Why not Vercel cron:** on Hobby it runs at most once a day, so the hourly schedule lives in GitHub Actions.

### D-04 Raw LIS archive — owner (provider)
The LIS terms allow keeping copies for research but not redistributing the original CSV files, so the raw archive must be private. Default: a private Cloudflare R2 bucket (S3-compatible, free tier). Alternative: a private GitHub repo. Derived tables (rates, features, forecasts) may be public.

### D-05 Historical range — set in Phase 0 (2026-12-14); owner choice between A and B
Use the earliest session whose files are complete and consistent, targeting 2016 or earlier. LegiScan (CC BY 4.0) is the fallback for any session where legacy LIS files are missing. Phase 0 records the choice here.

**Phase 0 finding (docs/RECON.md, Availability):** LIS CSV files exist only for 2022 (a fragment), 2023, 2024, 2025, 2026 and 2027. Every session from 1994 to 2021 returns 404 on both the legacy host and the blob, and the Internet Archive holds no older copies. The legacy "221" folder holds 2022 Special Session I, not the 2022 regular session.
- **Option A, LIS only (the default until the owner decides):** training sessions 2023, 2024 (legacy copy) and 2025; backtest folds 2024 and 2025; one-time test 2026; production trained through 2026. Two folds are thin for choosing a model, and there is no 2020-2021 unified-government analog for D-07.
- **Option B, LIS plus LegiScan for 2016-2022 (recommended):** restores the 2019-2025 folds and the 2020-2021 analog. Requires a free LegiScan API key, a second ingestion path, mapping LegiScan action text onto `sql/seeds/action_patterns.csv`, and an overlap check on 2023-2024 showing that both sources give the same labels.
- `config/splits.yaml` is unchanged until the owner chooses; under A, `first_training_session` becomes 2023 and `backtest_folds` becomes [2024, 2025].

### D-06 Validation design and the one-time 2026 test — decided
- **Backtest:** rolling origin. For each fold year 2019–2025, train on all earlier sessions and predict that year. These folds choose the model, hyperparameters, recency half-life and calibrator.
- **Test:** 2026 is scored once, after selection is frozen, by `model/evaluate.py --run-test`. The script sets `test_run_logged: true` in `config/splits.yaml` and appends the results here.
- **Production:** the production model is retrained through 2026 and frozen as v1.0.0 before Jan 13.
- **Test run log:** _(the evaluation script appends here)_

### D-07 Political regime handling — owner, proposed
- **Replaces** the first draft's fixed 5x weight on 2026 for the governor stage.
- **Regime features:** `unified_government`, `patron_matches_governor_party`, `patron_is_majority`, and interactions such as `party_line_final_vote × unified_government`.
- **Recency:** exponential recency weights whose half-life is tuned on the backtest folds.
- **Why:** 2026 is not the first unified session. 2020–2021 (Northam with a Democratic House and Senate) are the closest analog to 2027. A tuned half-life is defensible in an interview; "5x" is not.
- **Override:** the owner can still require extra weight on 2026; if so, record the number and the reason here.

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

### D-11 SQL organization — owner
Default: plain SQL files in `sql/` run by a small Python runner, with assertion files in `sql/tests/`. Alternative: dbt-duckdb, which adds built-in tests, documentation and a lineage graph, and shows up often in analyst job posts, at the cost of more setup. Either is fine; choose before Phase 2.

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

### D-16 Domain and identity — owner
Owner chooses the domain and the public contact. Until then the site uses the `*.vercel.app` URL and email sending stays off.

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

### D-24 Odd-year carryovers are resolved before day 1 — owner, proposed (Phase 0)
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

### D-25 Member party is not in LIS — owner (Phase 0)
Members.csv has house, id and name only, in both eras, and no other LIS file carries party. Patron party, majority status and party-line votes need a member-party table keyed by `member_id` (the padded `H0173` form) for every training session. Options: LegiScan people records (party, CC BY 4.0) or a hand-built public seed from the House and Senate rosters (about 140 members a session).

### D-26 Recon User-Agent contact — decided (Phase 0), pending open question 1
Phase 0 fetched with `BillOdds-Research/0.1 (+contact: placeholder-pending-owner)`. `scripts/recon/common.py` reads the `BILLODDS_CONTACT` environment variable so the real contact can be set without a code change.

### D-27 A bill's outcome is its final state — decided (Phase 0), built in Phase 2
Terminal-looking actions are sometimes undone. In 2026, 21 HB/SB had a continuance, a kill or a floor defeat followed by later progress, and 16 of them were enacted. HB496 is an example: continued on Feb 6, reconsidered on Feb 13, then Chapter 623. The label code therefore:
1. takes each bill's outcome from its **last** terminal event, never its first;
2. treats "Reconsidered by …" (seed event `reconsidered`) as reopening the bill;
3. does not use Bills.csv `Carried_over` as a label or as the carryover definition (see D-24);
4. for a bill continued into a special session (`Continued to <year> Sp. Sess.`), takes the outcome from the special-session file under the same bill number. In scope this affects only 2022 (47 bills, needed only if LegiScan adds 2022); the 2026 case, HB30, is a budget bill.

Phase 2 adds a label test for each kind, using HB496, HB994, SB328 and SB729 as fixtures.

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
