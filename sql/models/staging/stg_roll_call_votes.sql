-- Model:   stg_roll_call_votes
-- Grain:   one row per (roll_key, member) on a roll call
-- Keys:    unique (roll_key, member_key)
-- Inputs:  bronze.vote (LIS Vote.csv, 2023-2027), bronze.legiscan_roll_calls,
--          bronze.legiscan_votes, bronze.legiscan_bills
-- Leakage: a roll call is dated by the event it belongs to; features must take it through
--          fact_vote with event_date <= snapshot_date.
--
-- Member-level votes from both eras in one shape, so fact_vote can count them by party.
--   LIS:      roll_key 'lis:<session>:<vote id>', member_key the LIS member id (H0173).
--             Vote.csv codes: Y yea, N nay, A abstain, X not voting, P present (2025), blank.
--   LegiScan: roll_key 'ls:<roll_call_id>', member_key the people_id. Codes: 1 Yea, 2 Nay,
--             3 NV (not voting), 4 Absent.

-- [1] What: LIS member votes from the newest Vote.csv of each session.
--     | Why: Vote.csv is headerless "vote id, then (member, vote) pairs", already unpivoted in
--       bronze. | Edge cases: a stray first line ("10458X") has no member and is dropped.
WITH lis AS (
    SELECT
        'lis'                                                      AS roll_source,
        'lis:' || session_code || ':' || trim(vote_id)             AS roll_key,
        session_code                                               AS roll_session_code,
        trim(vote_id)                                              AS vote_id,
        CAST(NULL AS BIGINT)                                       AS roll_call_id,
        trim(member_id)                                            AS member_key,
        CASE trim(vote) WHEN 'Y' THEN 'yea' WHEN 'N' THEN 'nay' WHEN 'A' THEN 'abstain'
                        ELSE 'not_voting' END                      AS position
    FROM {{ source('bronze', 'vote') }}
    -- H0000 is in no roster, but House floor tallies only add up with it: it is the
    -- Speaker's vote in 2023-2024 Vote.csv. It is kept; its party comes from a sourced
    -- member_party_overrides row per session (person_key 'lis:H0000', D-43), in fact_vote.
    WHERE trim(coalesce(member_id, '')) <> ''
    QUALIFY fetched_at_utc = max(fetched_at_utc) OVER (PARTITION BY session_code)
),

-- [2] What: LegiScan member votes. | Why: the only roll calls for 2016-2022.
--     | Edge cases: 20212 is filed under 20211 like its bills (D-35); people_id is the person
--       key of dim_member, so no crosswalk is needed.
legiscan AS (
    SELECT
        'legiscan'                                                 AS roll_source,
        'ls:' || CAST(v.roll_call_id AS VARCHAR)                   AS roll_key,
        CASE v.session_code WHEN '20212' THEN '20211' WHEN '20222' THEN '20221'
                            ELSE v.session_code END                AS roll_session_code,
        CAST(NULL AS VARCHAR)                                      AS vote_id,
        CAST(v.roll_call_id AS BIGINT)                             AS roll_call_id,
        CAST(v.people_id AS VARCHAR)                               AS member_key,
        CASE CAST(v.vote_id AS INTEGER) WHEN 1 THEN 'yea' WHEN 2 THEN 'nay'
             WHEN 3 THEN 'not_voting' ELSE 'absent' END            AS position
    FROM {{ source('bronze', 'legiscan_votes') }} AS v
    QUALIFY v.fetched_at_utc = max(v.fetched_at_utc) OVER (PARTITION BY v.session_code)
)

SELECT DISTINCT * FROM lis
UNION ALL
SELECT DISTINCT * FROM legiscan
