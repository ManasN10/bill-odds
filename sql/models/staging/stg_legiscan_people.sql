-- Model:   stg_legiscan_people
-- Grain:   one row per (session_code, people_id) in LegiScan people records, 2016-2027
-- Keys:    unique (session_code, people_id)
-- Inputs:  bronze.legiscan_people
-- Leakage: party and district are as of LegiScan's dataset for that session (D-25).
--
-- 2021 Special Session I (20212) is filed under 20211, as for bills (D-35); a person in both
-- keeps the 20211 row. 2022 Special Session I (20222) is not a regular session and is dropped.

-- [1] What: newest dataset per session, renamed and normalized.
--     | Why: matching needs a lower-case surname and a list of given-name tokens (first name
--       and nickname). | Edge cases: one-letter tokens (initials) are dropped from the list.
WITH people AS (
    SELECT
        CASE session_code WHEN '20212' THEN '20211' ELSE session_code END AS session_code,
        session_code                                               AS source_session_code,
        CAST(people_id AS BIGINT)                                  AS people_id,
        trim(name)                                                 AS person_name,
        CASE role WHEN 'Rep' THEN 'H' WHEN 'Sen' THEN 'S' END      AS chamber,
        trim(district)                                             AS district,
        nullif(trim(party), '')                                    AS party,
        lower(trim(regexp_replace(last_name, '[\s-]+', ' ', 'g'))) AS last_name_norm,
        list_filter(
            string_split(lower(regexp_replace(
                coalesce(first_name, '') || ' ' || coalesce(nickname, ''), '["().]', ' ', 'g')), ' '),
            lambda x: len(x) > 1)                                  AS given_tokens
    FROM {{ source('bronze', 'legiscan_people') }}
    WHERE session_code <> '20222'
    QUALIFY fetched_at_utc = max(fetched_at_utc) OVER (PARTITION BY session_code)
)

-- [2] What: one row per person and session. | Why: 20211 and 20212 overlap.
--     | Edge cases: the 20211 row wins (one session, D-35).
SELECT *
FROM people
QUALIFY row_number() OVER (PARTITION BY session_code, people_id ORDER BY source_session_code
                           ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) = 1
