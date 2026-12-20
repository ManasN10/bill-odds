-- Assertions for mart_session_funnel: unique key, funnel order where it must hold, totals.
SELECT 'duplicate row' AS problem, session_code || ' ' || chamber_of_origin || ' ' || coalesce(patron_party, 'NULL') AS detail
FROM {{ ref('mart_session_funnel') }}
GROUP BY session_code, chamber_of_origin, patron_party HAVING count(*) > 1
UNION ALL
SELECT 'missing party', session_code || ' ' || chamber_of_origin
FROM {{ ref('mart_session_funnel') }} WHERE patron_party IS NULL
UNION ALL
SELECT 'enacted exceeds enrolled', session_code || ' ' || chamber_of_origin || ' ' || patron_party
FROM {{ ref('mart_session_funnel') }} WHERE n_m4 > n_m3 OR n_m3 > n_bills
UNION ALL
SELECT 'totals do not reconcile', session_code
FROM (SELECT session_code, sum(n_bills) AS n, sum(n_m4) AS e FROM {{ ref('mart_session_funnel') }} GROUP BY 1) AS m
FULL JOIN (SELECT b.session_code, count(*) AS n, sum(o.enacted) AS e
           FROM {{ ref('dim_bill') }} AS b
           JOIN {{ ref('label_bill_outcome') }} AS o USING (bill_key)
           WHERE b.is_in_scope AND NOT b.is_carryover GROUP BY 1) AS d
  USING (session_code)
WHERE m.n IS DISTINCT FROM d.n OR m.e IS DISTINCT FROM d.e
