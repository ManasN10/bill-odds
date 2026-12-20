-- Assertions for label_committee_fate: unique rows; kills consistent with the final outcome.
SELECT 'duplicate bill-committee' AS problem, bill_key AS detail
FROM {{ ref('label_committee_fate') }} GROUP BY bill_key, committee_family_key HAVING count(*) > 1
UNION ALL
SELECT 'killed in two committees', bill_key
FROM {{ ref('label_committee_fate') }} WHERE is_killed GROUP BY bill_key HAVING count(*) > 1
UNION ALL
SELECT 'no-vote or subcommittee kill without a kill', bill_key
FROM {{ ref('label_committee_fate') }}
WHERE (is_no_vote_death OR is_killed_in_subcommittee) AND NOT is_killed
UNION ALL
SELECT 'kill of a bill that did not fail', f.bill_key
FROM {{ ref('label_committee_fate') }} AS f
JOIN {{ ref('label_bill_outcome') }} AS o USING (bill_key)
WHERE f.is_killed AND o.terminal_class NOT IN ('failed', 'continued')
UNION ALL
SELECT 'amended report without a report', bill_key
FROM {{ ref('label_committee_fate') }}
WHERE (is_reported_amended AND NOT is_reported) OR (is_reported_substitute AND NOT is_reported_amended)
