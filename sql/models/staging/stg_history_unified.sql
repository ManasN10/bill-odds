-- Model:   stg_history_unified
-- Grain:   one row per bill action in a training or live session, from exactly one source
-- Keys:    unique (session_code, bill_number, event_seq)
-- Inputs:  stg_lis_history, stg_legiscan_history, stg_lis_provisional_events,
--          seed history_corrections
-- Leakage: none (dated actions only); event_seq is a total order for later as-of joins
--
-- Puts every source into one shape and one session code:
--   * 2016-2022 from LegiScan, 2023-2027 from LIS (D-05).
--   * 2021: the regular session (20211) continued as Special Session I (20212) under the same
--     bill numbers; they are one session (D-35). LegiScan's 20212 copy of a continued bill
--     repeats its 20211 history and then goes on; 20 of the 11,300 repeated rows are missing
--     from the copy, so the merge is a union with duplicates removed, not "take 20212" (D-35).
--   * 2022: 47 bills were continued to 2022 Special Session I (20222); their outcome comes
--     from the special-session record under the same number (D-27.4), merged the same way.
--   * 2027: provisional events from hourly Bills.csv versions, after History's coverage.
--   * As-of replay (dbt var asof_date: replay tests, and the live build under D-50): rows dated after that day, and sessions not begun by it, are dropped.
--   * Reviewed corrections: actions a source is missing, copied verbatim from the LIS website
--     bill page with its URL (seed history_corrections, D-44). They go through the same
--     action matcher and label rules as every other row.

-- [1] What: all sources stacked with a source_rank. | Why: one union feeds one ordering.
--     | Edge cases: provisional events get rank 2 so History wins ties on the same date;
--       corrections get rank 3, after every source row of the same day.
WITH stacked AS (
    SELECT session_code, source, source_era, source_session_code, bill_number, event_date,
           source_position, marker, action_text, source_refid, n_continuation_rows,
           CAST(NULL AS TIMESTAMPTZ) AS first_seen_utc, 0 AS source_rank
    FROM {{ ref('stg_lis_history') }}
    UNION ALL
    SELECT session_code, source, source_era, source_session_code, bill_number, event_date,
           source_position, marker, action_text, source_refid, n_continuation_rows,
           NULL, CASE WHEN session_code IN ('20212', '20222') THEN 1 ELSE 0 END
    FROM {{ ref('stg_legiscan_history') }}
    UNION ALL
    SELECT session_code, source, source_era, source_session_code, bill_number, event_date,
           source_position, marker, action_text, source_refid, n_continuation_rows,
           first_seen_utc, 2
    FROM {{ ref('stg_lis_provisional_events') }}
    UNION ALL
    SELECT session_code, 'history_correction', 'lis_website', session_code, bill_number,
           event_date,
           CAST(row_number() OVER (PARTITION BY session_code, bill_number
                                   ORDER BY event_date, action_text
                                   ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS BIGINT),
           marker, action_text, CAST(NULL AS VARCHAR), CAST(0 AS BIGINT),
           CAST(NULL AS TIMESTAMPTZ), 3
    FROM {{ ref('history_corrections') }}
),

-- [2] What: the 2022 bills continued to the special session.
--     | Why: only those 47 take 20222 rows; the rest of 20222 (its budget bill, new bills) is a
--       separate special session and out of scope. | Edge cases: matched on the action text
--       "Continued to 2022 Sp. Sess." in the regular-session record.
continued_2022 AS (
    SELECT DISTINCT bill_number
    FROM stacked
    WHERE session_code = '20221' AND regexp_matches(action_text, '^Continued to 2022 Sp\. Sess\.')
),

-- [3] What: relabel special-session rows with their regular session and number repeats.
--     | Why: `occurrence` tells the first and second identical action on the same day apart,
--       so the de-duplication below removes only true copies. | Edge cases: 2021 bills that
--       exist only in 20212 (HB5001, HB5002) are kept and filed under 20211.
relabeled AS (
    SELECT
        CASE source_session_code WHEN '20212' THEN '20211' WHEN '20222' THEN '20221'
             ELSE source_session_code END                     AS session_code,
        source, source_era, source_session_code, bill_number, event_date, source_position,
        marker, action_text, source_refid, n_continuation_rows, first_seen_utc, source_rank,
        row_number() OVER (
            PARTITION BY source_session_code, bill_number, event_date, marker, action_text
            ORDER BY source_position
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS occurrence
    FROM stacked
    WHERE source_session_code <> '20222'
       OR bill_number IN (SELECT bill_number FROM continued_2022)
),

-- [4] What: drop special-session rows that copy a regular-session row.
--     | Why: each action once. | Edge cases: the match needs date, marker, text and the same
--       occurrence number; a genuinely repeated action survives.
deduped AS (
    SELECT s.*
    FROM relabeled AS s
    WHERE s.source_rank <> 1
       OR NOT EXISTS (
            SELECT 1 FROM relabeled AS r
            WHERE r.source_rank = 0
              AND r.session_code = s.session_code
              AND r.bill_number = s.bill_number
              AND r.event_date = s.event_date
              AND r.marker = s.marker
              AND r.action_text = s.action_text
              AND r.occurrence = s.occurrence)
)

-- [5] What: assign event_seq, the total order of a bill's actions.
--     | Why: every ordered window downstream needs a total order for repeatable builds (D-38). | Edge cases:
--       same-date rows keep source order: regular session, then special session, then
--       provisional; within a source, file order (D-22).
SELECT
    session_code,
    session_code || ':' || bill_number                             AS bill_key,
    bill_number,
    event_date,
    row_number() OVER (
        PARTITION BY session_code, bill_number
        ORDER BY event_date, source_rank, source_position
        ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)          AS event_seq,
    marker,
    action_text,
    source_refid,
    source,
    source_era,
    source_session_code,
    source_position,
    source_rank,
    n_continuation_rows,
    first_seen_utc,
    source = 'lis_bills_provisional'                               AS is_provisional
FROM deduped
{% if var('asof_date') %}
-- As-of replay only (tests/test_leakage.py): the warehouse as it stood at the end of asof_date
-- knows no action dated after it. event_seq is unchanged for the rows kept, because the order
-- is by date first. Nor does it know a session that had not begun (dim_session drops those):
-- an odd-year record repeats its carryovers' even-year actions, so without the second test an
-- even-year replay kept 2025 rows dated in early 2024 for bills dim_bill does not list.
WHERE event_date <= DATE '{{ var("asof_date") }}'
  AND CAST(left(session_code, 4) AS INTEGER) <= {{ asof_session_year() }}
{% endif %}
