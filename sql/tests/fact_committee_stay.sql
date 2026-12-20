-- Assertions for fact_committee_stay: unique stays, ordered windows, known committees and kinds.
SELECT 'duplicate stay' AS problem, bill_key AS detail
FROM {{ ref('fact_committee_stay') }} GROUP BY bill_key, stay_no HAVING count(*) > 1
UNION ALL
SELECT 'exit not after entry', bill_key || ' #' || stay_no
FROM {{ ref('fact_committee_stay') }}
WHERE exit_seq <= entry_seq OR exit_date < entry_date
UNION ALL
SELECT 'stays out of order', a.bill_key || ' #' || a.stay_no
FROM {{ ref('fact_committee_stay') }} AS a
JOIN {{ ref('fact_committee_stay') }} AS b ON b.bill_key = a.bill_key AND b.stay_no = a.stay_no + 1
WHERE b.entry_seq <= a.entry_seq OR (a.exit_seq IS NOT NULL AND b.entry_seq < a.exit_seq)
UNION ALL
SELECT 'unknown committee', bill_key || ' ' || coalesce(committee_family_key, 'NULL')
FROM {{ ref('fact_committee_stay') }} AS s
WHERE NOT EXISTS (SELECT 1 FROM {{ ref('dim_committee_crosswalk') }} AS x
                  WHERE x.committee_family_key = s.committee_family_key)
UNION ALL
SELECT 'bad exit kind', bill_key || ' ' || exit_kind
FROM {{ ref('fact_committee_stay') }}
WHERE exit_kind NOT IN ('reported', 'reported_amended', 'discharged', 'killed', 'continued',
                        'incorporated', 'withdrawn', 'floor', 'rereferred', 'none')
UNION ALL
SELECT 'missing deadline or money flag', bill_key
FROM {{ ref('fact_committee_stay') }}
WHERE stage_deadline IS NULL OR is_money_committee IS NULL
UNION ALL
-- every in-scope bill of a closed session that was ever referred has a stay
SELECT 'referred bill without a stay', e.bill_key
FROM {{ ref('fact_bill_event') }} AS e
JOIN {{ ref('dim_bill') }} AS b ON b.bill_key = e.bill_key
WHERE b.is_in_scope AND e.event_type = 'referred' AND e.committee_family_key IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM {{ ref('fact_committee_stay') }} AS s WHERE s.bill_key = e.bill_key)
