# Decision log

Each decision has an ID that code comments and prompts can cite. **Owner** means the owner must approve or choose before the phase that depends on it; until then the default applies. When a decision changes, keep the old text, add the date and the reason, and update the affected config.

## Open questions for the owner (answer before Phase 1)
1. **Contact identity.** Which email goes in the crawler User-Agent and on the site? Will the site name you publicly?
2. **Domain.** Buy a domain (about $10–15 a year)? It is needed for email deliverability (SPF, DKIM, DMARC) and makes the site look credible. See D-16.
3. **Raw archive.** Use Cloudflare R2 (free tier) or a private GitHub repo? See D-04.
4. **Labels.** Approve D-01: incorporated bills count as "not enacted" on the headline forecast, with a separate "policy enacted" view.
5. **Regime handling.** Approve D-07, which replaces the fixed 5x weight on 2026.
6. **dbt.** Plain SQL files or dbt? See D-11.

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

### D-05 Historical range — set in Phase 0
Use the earliest session whose files are complete and consistent, targeting 2016 or earlier. LegiScan (CC BY 4.0) is the fallback for any session where legacy LIS files are missing. Phase 0 records the choice here.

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

---

## Log
_(Append dated entries here: decision ID, change, reason, who approved.)_
