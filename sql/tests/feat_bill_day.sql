-- Assertions for feat_bill_day: one row per spine row, required features present, values in
-- range, committee features only in committee. Leakage proofs (truncation, parity) are pytest
-- tests (tests/test_leakage.py); these catch shape errors.
SELECT 'row count differs from the spine' AS problem,
       CAST((SELECT count(*) FROM {{ ref('feat_bill_day') }}) AS VARCHAR) AS detail
WHERE (SELECT count(*) FROM {{ ref('feat_bill_day') }}) <> (SELECT count(*) FROM {{ ref('spine_bill_day') }})
UNION ALL
SELECT 'duplicate row', bill_key || ' ' || snapshot_date
FROM {{ ref('feat_bill_day') }} GROUP BY bill_key, snapshot_date HAVING count(*) > 1
UNION ALL
SELECT 'row not in the spine', f.bill_key || ' ' || f.snapshot_date
FROM {{ ref('feat_bill_day') }} AS f
ANTI JOIN {{ ref('spine_bill_day') }} AS s USING (bill_key, snapshot_date)
UNION ALL
SELECT 'required feature missing', bill_key || ' ' || snapshot_date
FROM {{ ref('feat_bill_day') }}
WHERE session_day IS NULL OR phase IS NULL OR days_to_crossover IS NULL
   OR days_to_committee_deadline IS NULL OR days_to_adjournment IS NULL OR is_prefiled IS NULL
   OR current_stage IS NULL OR total_events_to_date IS NULL OR events_last_7d IS NULL
   OR subcommittee_recommendation IS NULL OR patron_party IS NULL OR patron_is_majority IS NULL
   OR patron_matches_governor_party IS NULL OR unified_government IS NULL
   OR patron_bills_this_session IS NULL
UNION ALL
-- the spine stops before resolution, so no row can already be enacted
SELECT 'value out of range', bill_key || ' ' || snapshot_date
FROM {{ ref('feat_bill_day') }}
WHERE current_stage NOT BETWEEN 0 AND 3
   OR days_in_stage < 0 OR days_since_introduction < 0
   OR events_last_7d NOT BETWEEN 0 AND total_events_to_date
   OR subcommittee_recommendation NOT IN ('none', 'report', 'table', 'pbi', 'continue', 'other')
   OR patron_party NOT IN ('D', 'R')
   OR patron_bills_this_session < 1
   OR coalesce(patron_prior_pass_rate, 0) NOT BETWEEN 0 AND 1
   OR coalesce(committee_prior_kill_rate, 0) NOT BETWEEN 0 AND 1
   OR coalesce(committee_prior_no_vote_death_rate, 0) NOT BETWEEN 0 AND 1
   OR coalesce(last_vote_margin, 0) NOT BETWEEN 0 AND 1
   OR min_margin_to_date > last_vote_margin
   OR n_close_votes < 0 OR floor_vote_count < 0
UNION ALL
SELECT 'committee feature outside committee', bill_key || ' ' || snapshot_date
FROM {{ ref('feat_bill_day') }}
WHERE (committee_family IS NULL)
      <> (committee_backlog_as_of_d IS NULL)
   OR (committee_family IS NULL AND (pending_in_money_committee
                                     OR subcommittee_recommendation <> 'none'))
   OR committee_backlog_as_of_d < 1
