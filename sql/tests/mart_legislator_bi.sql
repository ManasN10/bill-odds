-- Assertions for mart_legislator_bi: unique key, rates in range, LES mean 1, bills reconcile.
SELECT 'duplicate row' AS problem, session_code || ' ' || person_key AS detail
FROM {{ ref('mart_legislator_bi') }} GROUP BY session_code, person_key HAVING count(*) > 1
UNION ALL
SELECT 'rate out of range', session_code || ' ' || person_key
FROM {{ ref('mart_legislator_bi') }}
WHERE coalesce(rate_m1, 0) NOT BETWEEN 0 AND 1 OR coalesce(rate_m4, 0) NOT BETWEEN 0 AND 1
   OR coalesce(bipartisan_copatron_index, 0) NOT BETWEEN 0 AND 1
   OR n_m4 > n_bills OR les_score < 0
UNION ALL
-- Volden-Wiseman normalization: the chamber's mean score is 1 whenever it has any bill
SELECT 'LES mean is not 1', session_code || ' ' || chamber
FROM {{ ref('mart_legislator_bi') }}
GROUP BY session_code, chamber
HAVING sum(n_bills) > 0 AND abs(avg(les_score) - 1) > 1e-9
UNION ALL
SELECT 'bills do not reconcile', session_code
FROM (SELECT session_code, sum(n_bills) AS n FROM {{ ref('mart_legislator_bi') }} GROUP BY 1) AS m
FULL JOIN (SELECT b.session_code, count(*) AS n
           FROM {{ ref('dim_bill') }} AS b
           JOIN {{ ref('label_bill_outcome') }} AS o USING (bill_key)
           WHERE b.is_in_scope AND NOT b.is_carryover GROUP BY 1) AS d
  USING (session_code)
WHERE m.n IS DISTINCT FROM d.n
