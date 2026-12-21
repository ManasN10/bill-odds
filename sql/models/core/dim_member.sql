-- Model:   dim_member
-- Grain:   one row per (session_code, person_key), regular sessions 2016-2027
-- Keys:    unique (session_code, person_key)
-- Inputs:  stg_legiscan_people, stg_lis_members, dim_member_crosswalk,
--          seeds member_crosswalk_manual and member_party_overrides
-- Leakage: party, chamber and district are LegiScan's values for that session (D-25). They are
--          known before the session opens, except for mid-session changes (a special election
--          winner appears in the session's list from the start); D-39 records this.
--          The list is whole-session with no service dates: it holds departed members and
--          their replacements (2017 Senate: 44 people). Never count seats or members from it;
--          seat counts come from config/political_context.yaml. chamber is the session's
--          last value. party_source and is_carried_forward are never features: carried rows
--          exist only in 2027, so they would identify the live session. Years-served features are cut off on the left: the list starts in 2016.
--
-- person_key is the LegiScan people_id as text, the one person key across both eras (D-25).
-- Members LegiScan never lists (reviewed in seed member_crosswalk_manual) get 'lis:<member_id>'.
-- party_source: 'legiscan'; 'legiscan_prior_session' (carried forward, [2b]); 'override' (a
-- sourced row in member_party_overrides, the only non-LegiScan party; it may correct an error
-- or fill a gap, each row with a cited source, D-25 as amended in D-43).
-- is_carried_forward: the row is a person's latest earlier LegiScan record, because that
-- session's LegiScan list lacks them (2027: Torian, Don Scott, McPike, Rice; D-43).
-- Leadership and committee-chair roles are not in any source we load (LIS CommitteeMembers is
-- in member-number order, not chair-first); D-39. Dropped from v1 by the owner (D-43).

-- [1] What: LegiScan's people per session, with any reviewed party correction.
--     | Why: D-25 makes LegiScan the party source for every session; overrides need a public
--       source and live in a seed so each one is visible. | Edge cases: none yet (header-only).
WITH legiscan AS (
    SELECT
        p.session_code,
        CAST(p.people_id AS VARCHAR)                               AS person_key,
        p.people_id,
        p.person_name,
        p.chamber,
        p.district,
        coalesce(o.party, p.party)                                 AS party,
        CASE WHEN o.party IS NOT NULL THEN 'override' ELSE 'legiscan' END AS party_source,
        FALSE                                                      AS is_carried_forward
    FROM {{ ref('stg_legiscan_people') }} AS p
    LEFT JOIN {{ ref('member_party_overrides') }} AS o
      ON o.session_code = p.session_code AND o.person_key = CAST(p.people_id AS VARCHAR)
),

-- [2] What: LIS members with no LegiScan person, one row per session they sat in.
--     | Why: without them their bills would have no patron party. | Edge cases: with no
--       LegiScan record there is no LegiScan party; the party comes only from a sourced row
--       in member_party_overrides (D-25), and is NULL (failing the test) without one.
lis_only AS (
    SELECT
        l.session_code,
        'lis:' || x.member_id                                      AS person_key,
        CAST(NULL AS BIGINT)                                       AS people_id,
        l.member_name                                              AS person_name,
        l.chamber,
        CAST(NULL AS VARCHAR)                                      AS district,
        o.party,
        'override'                                                 AS party_source,
        FALSE                                                      AS is_carried_forward
    FROM {{ ref('dim_member_crosswalk') }} AS x
    JOIN {{ ref('stg_lis_members') }} AS l USING (member_id)
    LEFT JOIN {{ ref('member_party_overrides') }} AS o
      ON o.session_code = l.session_code AND o.person_key = 'lis:' || x.member_id
    WHERE x.people_id IS NULL
),
-- [2b] What: LIS members whose LegiScan person is missing from that session's LegiScan list
--     but present in an earlier one; their latest earlier record is carried forward.
--     | Why: LegiScan's 2027 list lacks four sitting delegates (Torian, Don Scott, Kirk McPike,
--       Andrew Rice) who are in its 2026 list; the House elected in 2025 sits in both years.
--     | Edge cases: chamber comes from LIS (the member may have moved); the district is kept
--       only if the chamber is unchanged. Only earlier sessions are used.
carried AS (
    SELECT
        l.session_code,
        CAST(x.people_id AS VARCHAR)                               AS person_key,
        x.people_id,
        prior.person_name,
        l.chamber,
        CASE WHEN prior.chamber = l.chamber THEN prior.district END AS district,
        coalesce(o.party, prior.party)                             AS party,
        CASE WHEN o.party IS NOT NULL THEN 'override'
             ELSE 'legiscan_prior_session' END                     AS party_source,
        TRUE                                                       AS is_carried_forward
    FROM {{ ref('stg_lis_members') }} AS l
    JOIN {{ ref('dim_member_crosswalk') }} AS x USING (member_id)
    JOIN {{ ref('stg_legiscan_people') }} AS prior
      ON prior.people_id = x.people_id AND prior.session_code < l.session_code
    LEFT JOIN {{ ref('member_party_overrides') }} AS o
      ON o.session_code = l.session_code AND o.person_key = CAST(x.people_id AS VARCHAR)
    WHERE l.listed_in = 'members'
      AND NOT EXISTS (SELECT 1 FROM {{ ref('stg_legiscan_people') }} AS cur
                      WHERE cur.people_id = x.people_id AND cur.session_code = l.session_code)
    QUALIFY row_number() OVER (PARTITION BY l.session_code, x.people_id
                               ORDER BY prior.session_code DESC
                               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) = 1
),
-- [2d] What: all member-session rows together: LegiScan people, carried-forward members and
--     LIS-only members. | Why: one list for the final select. | Edge cases: the three parts do
--     not overlap by construction (each excludes what the earlier ones cover).
everyone AS (
    SELECT * FROM legiscan
    UNION ALL
    SELECT * FROM carried
    UNION ALL
    SELECT * FROM lis_only
),

-- [3] What: the LIS member id each person used in each session (2023 on).
--     | Why: LIS files (Sponsors, Vote) name members by member_id. | Edge cases: a member who
--       changed chambers has two ids over time; within one session the id in that session's
--       roster is chosen, preferring the one whose chamber matches LegiScan's.
lis_ids AS (
    SELECT l.session_code, coalesce(CAST(x.people_id AS VARCHAR), 'lis:' || x.member_id) AS person_key,
           l.member_id, l.chamber AS lis_chamber
    FROM {{ ref('stg_lis_members') }} AS l
    JOIN {{ ref('dim_member_crosswalk') }} AS x USING (member_id)
)

SELECT
    e.session_code,
    e.person_key,
    e.people_id,
    i.member_id,
    e.person_name,
    e.chamber,
    e.district,
    e.party,
    e.party_source,
    e.is_carried_forward
FROM everyone AS e
LEFT JOIN lis_ids AS i
  ON i.session_code = e.session_code AND i.person_key = e.person_key
QUALIFY row_number() OVER (
    PARTITION BY e.session_code, e.person_key
    ORDER BY (i.lis_chamber = e.chamber) DESC NULLS LAST, i.member_id
    ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) = 1
