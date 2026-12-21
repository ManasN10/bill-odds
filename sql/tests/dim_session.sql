-- Assertions for dim_session: unique sessions, deadlines in calendar order, day 1 present.
SELECT 'duplicate session' AS problem, session_code AS detail
FROM {{ ref('dim_session') }} GROUP BY session_code HAVING count(*) > 1
UNION ALL
SELECT 'missing day_1 or crossover', session_code FROM {{ ref('dim_session') }}
WHERE day_1 IS NULL OR crossover_date IS NULL
UNION ALL
SELECT 'deadlines out of order', session_code FROM {{ ref('dim_session') }}
WHERE NOT (day_1 < crossover_date AND crossover_date < coalesce(adjournment_date, DATE '9999-12-31'))
UNION ALL
-- A mid-session schedule revision (2021, D-49): both dates or neither, published before the day-1
-- end and before the revised end. fact_committee_stay uses the revised end outright as the stay
-- deadline, which is as of d only because the revision was public before the day-1 end.
SELECT 'schedule revision incomplete or out of order', session_code FROM {{ ref('dim_session') }}
WHERE (schedule_revised_on IS NULL) <> (revised_adjournment_date IS NULL)
   OR schedule_revised_on > scheduled_adjournment_date
   OR schedule_revised_on > revised_adjournment_date
