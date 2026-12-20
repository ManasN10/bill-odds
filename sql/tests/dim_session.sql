-- Assertions for dim_session: unique sessions, deadlines in calendar order, day 1 present.
SELECT 'duplicate session' AS problem, session_code AS detail
FROM {{ ref('dim_session') }} GROUP BY session_code HAVING count(*) > 1
UNION ALL
SELECT 'missing day_1 or crossover', session_code FROM {{ ref('dim_session') }}
WHERE day_1 IS NULL OR crossover_date IS NULL
UNION ALL
SELECT 'deadlines out of order', session_code FROM {{ ref('dim_session') }}
WHERE NOT (day_1 < crossover_date AND crossover_date < coalesce(adjournment_date, DATE '9999-12-31'))
