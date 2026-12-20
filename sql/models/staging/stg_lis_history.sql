-- Model:   stg_lis_history
-- Grain:   one row per LIS History.csv action after continuation lines are merged
-- Keys:    unique (session_code, bill_number, source_position)
-- Inputs:  bronze.history
-- Leakage: none (staging copies dated actions; nothing is aggregated)
--
-- LIS History.csv for 2023-2027 (legacy host for 2023-2024, blob for 2025+). Each row is one
-- action with a date but no time; the file order is the only order within a day (D-22).

-- [1] What: keep only the newest fetched copy of each session's History file.
--     | Why: live sessions can hold several versions; counting two would double every event.
--     | Edge cases: History is not hourly-versioned today, so this is normally a no-op.
WITH newest AS (
    SELECT *
    FROM {{ source('bronze', 'history') }}
    QUALIFY fetched_at_utc = max(fetched_at_utc) OVER (PARTITION BY session_code)
),

-- [2] What: split the one-letter chamber marker ("H", "S", "G", "C") off the description.
--     | Why: the seed patterns match the text after the marker, and the marker says which body
--       acted. | Edge cases: new-era governor rows have a leading space and no marker, so their
--       marker is ''; a description that is only "H" leaves empty text.
split AS (
    SELECT
        session_code,
        source_era,
        trim(bill_id)                                         AS bill_number,
        history_date                                          AS event_date,
        file_row_number                                       AS source_position,
        nullif(trim(history_refid), '')                       AS source_refid,
        coalesce(regexp_extract(history_description, '^\s*([HSGC])(\s+|$)', 1), '') AS marker,
        trim(regexp_replace(history_description, '^\s*[HSGC](\s+|$)', ''))         AS action_text
    FROM newest
),

-- [3] What: number the groups formed by a row and the continuation lines that follow it.
--     | Why: legacy files sometimes split one description over two rows ("... effective on the
--       1st day of the 4th month following the month" + "of adjournment of the ..."); D-31.3
--       merges the second half into the row above before pattern matching. | Edge cases: a
--       running sum over file order gives every continuation row its parent's group number.
grouped AS (
    SELECT
        *,
        sum(CASE WHEN regexp_matches(action_text, '^of adjournment of the', 'i') THEN 0 ELSE 1 END)
            OVER (PARTITION BY session_code, bill_number ORDER BY source_position
                  ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS group_no
    FROM split
)

-- [4] What: collapse each group to one row, keeping the parent's date, marker and position.
--     | Why: one action, one event. | Edge cases: continuation rows never carry a refid.
SELECT
    session_code,
    'lis'                                                          AS source,
    any_value(source_era)                                          AS source_era,
    session_code                                                   AS source_session_code,
    bill_number,
    arg_min(event_date, source_position)                           AS event_date,
    min(source_position)                                           AS source_position,
    arg_min(marker, source_position)                               AS marker,
    string_agg(action_text, ' ' ORDER BY source_position)          AS action_text,
    arg_min(source_refid, source_position)                         AS source_refid,
    count(*) - 1                                                   AS n_continuation_rows
FROM grouped
GROUP BY session_code, bill_number, group_no
