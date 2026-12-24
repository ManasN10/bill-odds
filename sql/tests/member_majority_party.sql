{{ config(tags=['needs_data']) }}
-- LegiScan's majority party in each chamber equals config/political_context.yaml, every
-- session 2016-2027 (D-25). Returns one row per mismatch.
--
-- The majority is the party whose members cast the most yea, nay or abstain votes on roll calls
-- in that chamber that session, which approximates the share of seats held over the session.
-- Counting people does not work: a session's list holds both a member who left and the
-- replacement (2017 Senate: 44 people for 40 seats, 22-22), and LegiScan's 2024-2025 district
-- numbers are pre-redistricting, so seats cannot be counted either. A session with no roll
-- calls yet (2027 before day 1) falls back to counting people.

-- [1] What: votes cast per person and session. | Why: weight for the majority.
WITH cast_votes AS (
    SELECT v.roll_session_code AS session_code,
           CASE WHEN v.roll_source = 'lis'
                THEN coalesce(CAST(x.people_id AS VARCHAR), 'lis:' || x.member_id)
                ELSE v.member_key END AS person_key,
           count(*) AS n_cast
    FROM {{ ref('stg_roll_call_votes') }} AS v
    LEFT JOIN {{ ref('dim_member_crosswalk') }} AS x
      ON v.roll_source = 'lis' AND x.member_id = v.member_key
    WHERE v.position IN ('yea', 'nay', 'abstain')
    GROUP BY ALL
),

-- [2] What: votes and people per party and chamber.
by_party AS (
    SELECT m.session_code, m.chamber, m.party,
           coalesce(sum(c.n_cast), 0) AS n_cast, count(*) AS n_people
    FROM {{ ref('dim_member') }} AS m
    LEFT JOIN cast_votes AS c USING (session_code, person_key)
    GROUP BY m.session_code, m.chamber, m.party
),
-- [3] What: the party with the most votes cast per session and chamber. | Why: compared with
--     config. | Edge cases: ties break on the number of members, then the party name.
majority AS (
    SELECT session_code, chamber, party
    FROM by_party
    QUALIFY row_number() OVER (PARTITION BY session_code, chamber
                               ORDER BY n_cast DESC, n_people DESC, party
                               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) = 1
)

SELECT 'majority_party_mismatch' AS check_name,
       m.session_code || ' ' || m.chamber || ': legiscan ' || m.party || ' vs config '
       || coalesce(CASE m.chamber WHEN 'H' THEN s.house_majority ELSE s.senate_majority END, 'null')
       AS detail
FROM majority AS m
JOIN {{ ref('dim_session') }} AS s USING (session_code)
WHERE m.party IS DISTINCT FROM CASE m.chamber WHEN 'H' THEN s.house_majority ELSE s.senate_majority END

UNION ALL
-- Every regular session has a majority row for both chambers.
SELECT 'no_members', s.session_code || ' ' || c.chamber
FROM {{ ref('dim_session') }} AS s
CROSS JOIN (VALUES ('H'), ('S')) AS c(chamber)
LEFT JOIN majority AS m ON m.session_code = s.session_code AND m.chamber = c.chamber
WHERE s.session_kind = 'regular' AND m.party IS NULL
