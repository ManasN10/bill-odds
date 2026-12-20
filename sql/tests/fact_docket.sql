-- Assertions for fact_docket. Each block returns violating rows.
SELECT 'duplicate_key' AS check_name,
       bill_key || ' ' || committee_id || ' ' || coalesce(subcommittee_no, '-') || ' '
       || CAST(meeting_date AS VARCHAR) AS detail
FROM {{ ref('fact_docket') }}
GROUP BY bill_key, committee_id, subcommittee_no, meeting_date HAVING count(*) > 1

UNION ALL
SELECT 'missing_date_or_committee', bill_key
FROM {{ ref('fact_docket') }}
WHERE meeting_date IS NULL OR committee_family_key IS NULL

UNION ALL
-- A docketed bill exists in dim_bill.
SELECT 'docket_bill_unknown', d.bill_key
FROM {{ ref('fact_docket') }} AS d
LEFT JOIN {{ ref('dim_bill') }} AS b USING (bill_key)
WHERE b.bill_key IS NULL
