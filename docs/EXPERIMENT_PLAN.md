# Experiment plan: exp-why-card-position-v1

The plan for the site's one A/B test, written and committed before any visitor is assigned (D-14). The code lives in `web/src/lib/experiment.ts` (assignment), `web/src/lib/analytics.ts` (events) and `model/experiment.py` (power and readout). Choices made in the build are recorded in D-64.

**Status: not running.** It needs analytics (a PostHog project) and two build switches, listed at the end. Until it is switched on, every visitor gets the open card.

## Question and hypothesis
Each bill page explains its forecast in a section called "Why the model thinks this". Does showing that explanation as an open card right under the forecast make readers more likely to follow the bill than showing it as a collapsed section lower down?

- **Control:** collapsed, directly below the stage funnel.
- **Test:** an open card right under the forecast.
- **Hypothesis:** the open card raises the share of exposed visitors who submit the follow form. Seeing why a bill's chances are what they are is the page's main value, and a reader who understands it is more likely to want updates.

The explanation is the same text in both arms, and neither arm hides it (D-14). Only its position, and whether it starts open, differ.

## Unit, assignment and exposure
- **Unit: the visitor.** A visitor is a random id kept in the browser's local storage (`bo_vid`), created on the first page view of a visitor who has not set Do Not Track or Global Privacy Control. It contains nothing about the person. Visitors who refuse tracking are not in the experiment, get the open card, and send nothing.
- **Assignment: 50/50, local and deterministic.** The variant is FNV-1a (32 bits) of `exp-why-card-position-v1:<visitor id>`, even for control and odd for test. A small script in the page's `<head>` sets it before the first paint, and CSS shows that variant's placement.
  - So nothing waits on the network, and the layout never shifts. Both placements are in the HTML and the other one is never displayed.
  - A visitor keeps their variant for as long as the id is kept.
  - 20,000 random ids split 50.0% ± 1.5% in `web/src/lib/experiment.test.ts`.
  - PostHog's own flag evaluation is not used: it would wait on a network call and could disagree with the first paint (D-64).
- **Exposure:** the first view of a bill page, reported as PostHog's `$feature_flag_called` event with `$feature_flag = exp-why-card-position-v1` and `$feature_flag_response = control | test`. Only exposed visitors are analysed.

## Metrics
- **Primary:** `follow_form_submitted` per exposed visitor. That is the share of exposed visitors who submitted the follow form at least once with a valid-looking address. It is counted in the browser, and the address is never sent.
- **Secondary:**
  - `follow_confirmed` per exposed visitor. It is sent by the server under the same anonymous id when the address confirms.
  - `why_card_viewed` per exposed visitor. It fires when the explanation's body comes into view: for control, only once the section has been opened.
- **Guardrails** (reported by arm and judged against these limits):
  - *Bounces within 10 seconds:* exposed visitors with a single page view and no `bill_dwell_10s`. Broken if the test arm's rate is more than 5 points above control's.
  - *Unsubscribe rate:* unsubscribed among confirmed subscribers by `subscribers.experiment_variant` in the alerts database. Broken if test is more than double control's, with at least 20 unsubscribes in all.
  - *Largest contentful paint on bill pages* (`web_vital_lcp`): broken if either arm's 75th percentile exceeds 2.5 seconds, or test's exceeds control's by more than 200 ms.

## Power
Recomputed by `uv run python -m model.experiment power` (two-sided two-proportion test, alpha 0.05, power 0.80, 5% baseline; formula in `model/experiment.py`). It is not copied from D-14, and it matches D-14's figures:

Visitors per arm needed for 5% -> 7.5%: 1,471

| Visitors per arm | Smallest detectable lift (alpha 0.05, power 0.80) |
|---|---|
| 300 | 5.0% -> 11.2% |
| 500 | 5.0% -> 9.6% |
| 1,000 | 5.0% -> 8.1% |
| 1,500 | 5.0% -> 7.5% |
| 2,500 | 5.0% -> 6.9% |

At the traffic D-14 expects (about 500 exposed visitors per arm), only a large effect would be detected. A null or inconclusive result is the likely outcome and will be reported as such.

## Decision rule (Bayesian)
- Each arm's submission rate gets a Beta(1, 1) prior and a Beta posterior. They are compared with 200,000 Monte Carlo draws under a fixed seed.
- **Ship the open card** only if P(test > control) ≥ 95% **and** the expected loss of shipping it, E[max(p_control − p_test, 0)], is under 0.5 points.
- **Otherwise the result is inconclusive.** The posterior is reported as it is: P(test > control), the expected loss, and the 95% credible interval of the difference. The site keeps the open card, its pre-experiment default.
- A broken guardrail stops the experiment early and the open card stays.
- **How often the rule ships a test with no real effect:** about 1 time in 20, since it is a one-sided 95% rule. Over 1,000 simulated null experiments at 1,000 visitors per arm it shipped 6.2% of them (`tests/test_experiment.py`). At these sample sizes the loss limit barely changes that.
- **Known effect:** simulated at 5% → 8% with 4,000 per arm, the rule ships, and the credible interval contains the true difference.

## Sample-ratio mismatch
Before anything else, the assignment counts of exposed visitors are tested against 50/50 with a chi-square test (one degree of freedom). If p < 0.001, the split is broken and the result is void, whatever it shows. A broken split usually means visitors were lost or double-counted in one arm. In the test suite, a simulated 1,200/800 split with a real effect is voided. A visitor seen in both variants stops the readout with an error.

## Exclusions
- Visitors who refuse tracking are never in the data (Do Not Track, Global Privacy Control).
- **Bots:** posthog-js drops the events of browsers it recognizes as bots before sending. If the export has an `is_bot` column, rows marked true are dropped too; without it, nothing more is filtered.
- **The owner's own devices:** opening any page with `#internal` once marks the browser, and every later event carries `internal: true`.
- **Not exposed:** visitors who never viewed a bill page.

## Stopping rule
Run from the day it is switched on until the end of the regular session (adjournment, `config/session_calendar.yaml`, estimated Feb 27, 2027), unless a guardrail breaks. Results are not peeked at to decide when to stop. The readout is run once, after the stop.

## Readout
- Export the experiment's events from PostHog as CSV (columns `distinct_id`, `event`, `timestamp`, `$feature_flag`, `$feature_flag_response`, `internal`; `is_bot` if available).
- Then run `uv run python -m model.experiment readout events.csv`. It writes `data/_local/experiment/readout.md`, which follows this template:

```
# Readout: exp-why-card-position-v1

**Decision: <ship test | inconclusive | invalid: sample ratio mismatch>.** (Rule: ...)

| | Control (collapsed) | Test (open card) |
|---|---|---|
| Exposed visitors | n | n |
| Follow form submitted (primary) | x% | y% |
| Follow confirmed | x% | y% |
| Why card viewed | x% | y% |
| Bounced within 10 s (guardrail) | x% | y% |

- Visitors in the export; excluded (not exposed, internal or bots).
- Split check: chi-square, p (mismatch or not).
- P(test > control). Expected loss of shipping the test.
- Difference in submission rate, 95% credible interval.
- Guardrails read separately: unsubscribe rate by variant, bill-page LCP.
```

The committed readout will go in `reports/experiment/`, with the decision recorded in `docs/DECISIONS.md`.

## Privacy
- Events carry no email address, no text typed into a form (a search is reported only as its kind and its number of results), and no IP address.
- Every URL is cut to its path before sending, so no search, confirmation or unsubscribe token can leave in a query string.
- Events go through this site's `/ingest` path. Session replay, autocapture, heatmaps, surveys and PostHog's remote scripts are off, and visitors are never identified.
- The PostHog project must have "Discard client IP data" switched on (an account setting; see below).

## Switching it on (owner)
1. Create a PostHog project (US or EU region). Switch on "Discard client IP data", and leave person profiles and session replay off.
2. In Vercel, set `NEXT_PUBLIC_POSTHOG_KEY` (the project key, which is public by design) and, for the EU region, `NEXT_PUBLIC_POSTHOG_REGION=eu`. Redeploy. Analytics are then on, but the experiment is not.
3. The privacy page switches its text from the same build variables (it describes analytics as off until the key is set). Check it after the deploy.
4. To start the experiment: set `NEXT_PUBLIC_EXPERIMENT_WHY_CARD=on` and redeploy. Record the start date in `docs/DECISIONS.md`.
