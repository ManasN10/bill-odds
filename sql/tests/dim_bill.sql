{{ config(tags=['needs_data']) }}
-- Assertions for dim_bill.
-- [1] unique bill_key; [2] scope rules (invariant 3); [3] the 2021 special session is folded
-- into 20211; [4] carryovers only in odd years; [5] every bill with events is listed.
SELECT 'duplicate bill_key' AS problem, bill_key AS detail
FROM {{ ref('dim_bill') }} GROUP BY bill_key HAVING count(*) > 1
UNION ALL
SELECT 'in scope but not HB/SB', bill_key FROM {{ ref('dim_bill') }}
WHERE is_in_scope AND NOT regexp_matches(bill_number, '^(HB|SB)[1-9][0-9]*$')
UNION ALL
SELECT 'budget title in scope', bill_key FROM {{ ref('dim_bill') }}
WHERE is_in_scope AND title_current = 'Budget Bill.'
UNION ALL
SELECT 'config budget bill in scope', b.bill_key
FROM {{ ref('dim_bill') }} AS b
JOIN {{ source('config', 'excluded_bills') }} AS x USING (session_code, bill_number)
WHERE b.is_in_scope
UNION ALL
SELECT 'config budget bill missing from dim_bill', x.session_code || ':' || x.bill_number
FROM {{ source('config', 'excluded_bills') }} AS x
LEFT JOIN {{ ref('dim_bill') }} AS b USING (session_code, bill_number)
WHERE b.bill_key IS NULL AND x.session_code IN (SELECT session_code FROM {{ ref('dim_session') }})
UNION ALL
SELECT 'special-session code in dim_bill', bill_key FROM {{ ref('dim_bill') }}
WHERE session_code IN ('20212', '20222')
UNION ALL
SELECT 'carryover in an even year', bill_key FROM {{ ref('dim_bill') }}
WHERE is_carryover AND session_year % 2 = 0
UNION ALL
SELECT 'bill with events but no dim_bill row', e.bill_key
FROM (SELECT DISTINCT bill_key FROM {{ ref('fact_bill_event') }}) AS e
LEFT JOIN {{ ref('dim_bill') }} AS b USING (bill_key)
WHERE b.bill_key IS NULL
UNION ALL
-- Scope reasons are the known ones (resolution, budget_bill, or a written config reason).
SELECT 'unknown excluded_reason', bill_key || ' ' || excluded_reason FROM {{ ref('dim_bill') }}
WHERE excluded_reason NOT IN ('resolution', 'budget_bill', 'not_a_bill')
UNION ALL
-- Every in-scope bill has a filing chief patron (D-25: a patron is needed for party).
SELECT 'in-scope bill without chief_patron_id', bill_key FROM {{ ref('dim_bill') }}
WHERE is_in_scope AND chief_patron_id IS NULL
UNION ALL
-- Introduced titles exist for LIS-era bills (2023 on): at most 1% may lack an introduced
-- summary (14 of 9,545 today).
SELECT 'introduced_title coverage', session_code || ': ' || CAST(count(*) - count(introduced_title) AS VARCHAR)
FROM {{ ref('dim_bill') }}
WHERE is_in_scope AND source = 'lis'
GROUP BY session_code
HAVING count(introduced_title) < 0.99 * count(*)
UNION ALL
-- A companion group spans both chambers and holds only in-scope bills of one session.
SELECT 'companion group not cross-chamber', companion_group_id
FROM {{ ref('dim_bill') }}
WHERE companion_group_id IS NOT NULL
GROUP BY companion_group_id
HAVING count(DISTINCT chamber_of_origin) < 2 OR count(DISTINCT session_code) > 1
    OR bool_or(NOT is_in_scope)
