-- Model:   stg_legiscan_history
-- Grain:   one row per LegiScan history action after continuation lines are merged
-- Keys:    unique (source_session_code, bill_number, source_position)
-- Inputs:  bronze.legiscan_history
-- Leakage: none (staging copies dated actions)
--
-- LegiScan carries the 2016-2022 sessions that LIS no longer publishes as CSV (D-05). Its
-- `action` text is LIS's History text, its `chamber` is H/S, and governor and conference rows
-- have an empty chamber and a "Governor:" or "Conference:" prefix instead.
-- 2023 and 2024 are in bronze only for the overlap check and the parity test (D-28, D-29); LIS
-- is their source here, except in the overlap build (sql/macros/source_selection.sql).

-- [1] What: keep the training-era LegiScan sessions, newest dataset only.
--     | Why: one source per session; 20231/20241 come from LIS outside the overlap build.
--       | Edge cases: 20212 and 20222
--       (2021 and 2022 Special Session I) are kept: stg_history_unified folds them into their
--       regular sessions (D-35).
WITH newest AS (
    SELECT *
    FROM {{ source('bronze', 'legiscan_history') }}
    WHERE session_code IN {{ legiscan_history_sessions() }}
    QUALIFY fetched_at_utc = max(fetched_at_utc) OVER (PARTITION BY session_code)
),

-- [2] What: turn LegiScan's chamber column and "Governor:"/"Conference:" prefix into the same
--     one-letter marker LIS uses. | Why: the seed's chamber_scope rule is written for LIS
--     markers. | Edge cases: an empty chamber without a prefix keeps marker ''.
split AS (
    SELECT
        session_code,
        trim(bill_number)                                     AS bill_number,
        "date"                                                AS event_date,
        CAST(history_position AS BIGINT)                      AS source_position,
        CASE
            WHEN regexp_matches(action, '^\s*Governor:') THEN 'G'
            WHEN regexp_matches(action, '^\s*Conference:') THEN 'C'
            WHEN chamber IN ('H', 'S') THEN chamber
            ELSE ''
        END                                                   AS marker,
        trim(regexp_replace(action, '^\s*(Governor|Conference):\s*', '')) AS action_text
    FROM newest
),

-- [3] What: group a row with the continuation lines that follow it (same rule as LIS).
--     | Why: LegiScan copies LIS's split rows, e.g. "Governor: of adjournment of the 2022
--       Special Session l)". | Edge cases: ordered by LegiScan's history_position (D-28).
grouped AS (
    SELECT
        *,
        sum(CASE WHEN regexp_matches(action_text, '^of adjournment of the', 'i') THEN 0 ELSE 1 END)
            OVER (PARTITION BY session_code, bill_number ORDER BY source_position
                  ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS group_no
    FROM split
)

-- [4] What: one row per action. | Why: as LIS. | Edge cases: LegiScan has no refid column.
SELECT
    session_code,
    'legiscan'                                                     AS source,
    'legiscan'                                                     AS source_era,
    session_code                                                   AS source_session_code,
    bill_number,
    arg_min(event_date, source_position)                           AS event_date,
    min(source_position)                                           AS source_position,
    arg_min(marker, source_position)                               AS marker,
    string_agg(action_text, ' ' ORDER BY source_position)          AS action_text,
    CAST(NULL AS VARCHAR)                                          AS source_refid,
    count(*) - 1                                                   AS n_continuation_rows
FROM grouped
GROUP BY session_code, bill_number, group_no
