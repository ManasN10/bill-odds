-- Model:   stg_legiscan_roll_calls
-- Grain:   one row per LegiScan roll call on an HB or SB
-- Keys:    unique (roll_key)
-- Inputs:  bronze.legiscan_roll_calls, bronze.legiscan_bills
-- Leakage: none by itself; dated by roll-call date.
--
-- LegiScan roll calls carry no id that appears in history text, so fact_vote matches them to
-- events by bill, date, chamber and the yea/nay counts (D-41).

-- [1] What: roll calls with the bill they belong to. | Why: the match key needs bill_key.
--     | Edge cases: 20212 and 20222 roll calls fold into 20211 and 20221 with their bills.
SELECT
    'ls:' || CAST(r.roll_call_id AS VARCHAR)                       AS roll_key,
    CAST(r.roll_call_id AS BIGINT)                                 AS roll_call_id,
    CASE r.session_code WHEN '20212' THEN '20211' WHEN '20222' THEN '20221'
                        ELSE r.session_code END                    AS session_code,
    r.session_code                                                 AS source_session_code,
    CASE r.session_code WHEN '20212' THEN '20211' WHEN '20222' THEN '20221'
                        ELSE r.session_code END || ':' || trim(b.bill_number) AS bill_key,
    CAST(r.date AS DATE)                                           AS roll_date,
    trim(r.chamber)                                                AS chamber,
    CAST(r.yea AS INTEGER)                                         AS yea,
    CAST(r.nay AS INTEGER)                                         AS nay,
    -- the official tally LegiScan copies into desc ("House: Passed House (99-Y 0-N)"); in 2016
    -- the House roll calls' yea field is 1-3 above it (the member list agrees with desc), so
    -- matching uses this tally first (D-41)
    coalesce(TRY_CAST(nullif(regexp_extract(r."desc", '\(\s*(\d+)\s*-\s*Y', 1), '') AS INTEGER),
             CAST(r.yea AS INTEGER))                               AS tally_yea,
    coalesce(TRY_CAST(nullif(regexp_extract(r."desc", '\(\s*\d+\s*-\s*Y\s+(\d+)\s*-\s*N', 1), '') AS INTEGER),
             CAST(r.nay AS INTEGER))                               AS tally_nay,
    r."desc"                                                       AS roll_desc
FROM {{ source('bronze', 'legiscan_roll_calls') }} AS r
JOIN {{ source('bronze', 'legiscan_bills') }} AS b
  ON b.bill_id = r.bill_id AND b.session_code = r.session_code
WHERE regexp_matches(trim(b.bill_number), '^(HB|SB)[1-9][0-9]*$')
QUALIFY r.fetched_at_utc = max(r.fetched_at_utc) OVER (PARTITION BY r.session_code)
    AND b.fetched_at_utc = max(b.fetched_at_utc) OVER (PARTITION BY b.session_code)
