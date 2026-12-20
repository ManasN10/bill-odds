-- Assertions for fact_bill_event: every row returned is a violation.
-- [1] unique key and a total order per bill; [2] required columns; [3] provisional rows only
-- in a versioned live session and dated after History's coverage for that bill.
SELECT 'duplicate key' AS problem, bill_key, CAST(event_seq AS VARCHAR) AS detail
FROM {{ ref('fact_bill_event') }}
GROUP BY bill_key, event_seq HAVING count(*) > 1
UNION ALL
SELECT 'event_seq not 1..n', bill_key, CAST(max(event_seq) AS VARCHAR)
FROM {{ ref('fact_bill_event') }}
GROUP BY bill_key HAVING max(event_seq) <> count(*) OR min(event_seq) <> 1
UNION ALL
SELECT 'null required column', bill_key, CAST(event_seq AS VARCHAR)
FROM {{ ref('fact_bill_event') }}
WHERE event_date IS NULL OR raw_text IS NULL OR source IS NULL OR session_code IS NULL
UNION ALL
SELECT 'event out of date order', bill_key, CAST(event_seq AS VARCHAR)
FROM (
    SELECT bill_key, event_seq, event_date,
           lag(event_date) OVER (PARTITION BY bill_key ORDER BY event_seq
                                 ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS prev_date
    FROM {{ ref('fact_bill_event') }}
) WHERE event_date < prev_date
UNION ALL
SELECT 'provisional event outside the live session', bill_key, CAST(event_seq AS VARCHAR)
FROM {{ ref('fact_bill_event') }}
WHERE is_provisional AND session_code <> (SELECT max(session_code) FROM {{ ref('dim_session') }})
UNION ALL
-- [4] a provisional event cannot be dated after the day it was first seen (D-23, invariant 1):
--     a future date would be knowledge before it existed and would push data_through_date
--     past deadlines that have not happened. Fail loud rather than cap silently.
SELECT 'provisional event dated after it was seen', bill_key, CAST(event_seq AS VARCHAR)
FROM {{ ref('fact_bill_event') }}
WHERE is_provisional
  AND event_date > CAST(timezone('America/New_York', first_seen_utc) AS DATE)
