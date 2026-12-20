-- Assertions for spine_bill_day: unique rows, inside each bill's window, no row on or after
-- resolution or on a day the bill is dead by rule (D-46), contiguous daily rows, the gate, and
-- every eligible bill present.
SELECT 'duplicate row' AS problem, bill_key || ' ' || snapshot_date AS detail
FROM {{ ref('spine_bill_day') }} GROUP BY bill_key, snapshot_date HAVING count(*) > 1
UNION ALL
SELECT 'row on or after resolution', s.bill_key || ' ' || s.snapshot_date
FROM {{ ref('spine_bill_day') }} AS s
JOIN {{ ref('label_bill_outcome') }} AS o USING (bill_key)
WHERE s.snapshot_date >= o.resolution_date
UNION ALL
SELECT 'row outside the data', s.bill_key || ' ' || s.snapshot_date
FROM {{ ref('spine_bill_day') }} AS s
JOIN {{ ref('dim_session') }} AS d USING (session_code)
WHERE s.snapshot_date < s.first_seen_date OR s.snapshot_date > d.data_through_date
UNION ALL
SELECT 'bad kind or phase', bill_key || ' ' || row_kind || ' ' || phase
FROM {{ ref('spine_bill_day') }}
WHERE row_kind NOT IN ('filing', 'day_0', 'prefile_weekly', 'daily')
   OR phase NOT IN ('prefile', 'session', 'governor', 'reconvened')
   OR (row_kind IN ('day_0', 'prefile_weekly') AND phase <> 'prefile')
   OR (row_kind = 'daily' AND phase = 'prefile')
   OR (session_day <= 0) <> (phase = 'prefile')
UNION ALL
-- from day 1 on, a bill has a row every day until its last one, unless a terminal event was
-- later undone (those days are dropped, D-46)
SELECT 'gap in daily rows', s.bill_key
FROM {{ ref('spine_bill_day') }} AS s
WHERE s.session_day >= 1
  AND NOT EXISTS (SELECT 1 FROM {{ ref('fact_bill_event') }} AS e
                  WHERE e.bill_key = s.bill_key AND e.terminal_class IS NOT NULL)
GROUP BY s.bill_key
HAVING count(*) <> datediff('day', min(s.snapshot_date), max(s.snapshot_date)) + 1
UNION ALL
-- no row on a day the bill is dead by rule: unpassed by its chamber on or after crossover
SELECT 'row after crossover without passage', s.bill_key || ' ' || s.snapshot_date
FROM {{ ref('spine_bill_day') }} AS s
JOIN {{ ref('dim_session') }} AS d USING (session_code)
WHERE s.snapshot_date >= d.crossover_date AND s.first_seen_date < d.crossover_date
  AND NOT EXISTS (SELECT 1 FROM {{ ref('fact_bill_event') }} AS e
                  WHERE e.bill_key = s.bill_key AND e.milestone IN ('M2', 'M3', 'M4')
                    AND e.event_date <= s.snapshot_date)
UNION ALL
-- HB496 (2026): continued Feb 6, reconsidered Feb 13; no row in between (D-27, D-46)
SELECT 'row between a terminal event and its reopening', bill_key || ' ' || snapshot_date
FROM {{ ref('spine_bill_day') }}
WHERE bill_key = '20261:HB496' AND snapshot_date BETWEEN DATE '2026-02-06' AND DATE '2026-02-12'
UNION ALL
SELECT 'LegiScan session in the spine with the gate closed', s.session_code
FROM {{ ref('spine_bill_day') }} AS s
JOIN {{ ref('dim_bill') }} AS b USING (bill_key)
WHERE b.source = 'legiscan' AND NOT {{ 'TRUE' if var('include_legiscan_sessions') else 'FALSE' }}
GROUP BY s.session_code
UNION ALL
-- an eligible bill open for at least one day after it appeared must have rows
SELECT 'eligible bill missing', b.bill_key
FROM {{ ref('dim_bill') }} AS b
JOIN {{ ref('label_bill_outcome') }} AS o USING (bill_key)
JOIN {{ ref('dim_session') }} AS d ON d.session_code = b.session_code
WHERE b.is_in_scope
  AND ({{ 'TRUE' if var('include_legiscan_sessions') else 'FALSE' }} OR b.source = 'lis')
  AND NOT (b.is_carryover AND coalesce(o.resolution_date < d.day_1, FALSE))
  AND coalesce(o.resolution_date, d.data_through_date + 1)
        > CASE WHEN b.is_carryover THEN d.day_1 - 1
               ELSE least(coalesce(b.introduction_date, b.first_event_date),
                          coalesce(b.first_event_date, b.introduction_date)) END
  AND CASE WHEN b.is_carryover THEN d.day_1 - 1
           ELSE least(coalesce(b.introduction_date, b.first_event_date),
                      coalesce(b.first_event_date, b.introduction_date)) END <= d.data_through_date
  AND NOT EXISTS (SELECT 1 FROM {{ ref('spine_bill_day') }} AS s WHERE s.bill_key = b.bill_key)
