-- Model:   dim_member_crosswalk
-- Grain:   one row per LIS member_id (2023-2027)
-- Keys:    unique (member_id)
-- Inputs:  stg_lis_members, stg_legiscan_people, seed member_crosswalk_manual
-- Leakage: identity only.
--
-- Maps the LIS member id (padded "H0173" form) to the LegiScan people_id, the person key that
-- spans every session (D-25). LIS ids are the House's and Senate's own member numbers and stay
-- the same across sessions; a member who moves chambers gets a new LIS id but keeps one
-- LegiScan person, so several member_ids can share a people_id.
--
-- Members.csv has no district, so matching uses chamber and name:
--   score = number of given-name tokens shared (first name or nickname)
--         + 0.5 if the first initials agree ("David" / "Dave", "Christopher" / "Chris")
-- and a candidate must share the surname (the LIS full name ends with LegiScan's last name,
-- which also handles compound surnames like "Michelle Lopes Maldonado").

-- [1] What: same-session, same-chamber candidates with a score.
--     | Why: a person's chamber and session pin most matches down. | Edge cases: two members
--       with one surname (Don and Phillip Scott) are told apart by the given-name score.
WITH same_session AS (
    SELECT
        l.member_id, l.session_code, p.people_id,
        len(list_intersect(string_split(trim(l.full_name_norm), ' '), p.given_tokens))
          + CASE WHEN left(trim(l.full_name_norm), 1) = left(coalesce(p.given_tokens[1], ''), 1)
                 THEN 0.5 ELSE 0 END                               AS score
    FROM {{ ref('stg_lis_members') }} AS l
    JOIN {{ ref('stg_legiscan_people') }} AS p
      ON p.session_code = l.session_code AND p.chamber = l.chamber
     AND ends_with(l.full_name_norm, ' ' || p.last_name_norm)
),

-- [2] What: the person each member_id matches best, summed over sessions.
--     | Why: one session's people list can be incomplete (LegiScan 2027 lacks Don Scott, so
--       2027 alone would offer only Phillip Scott); summing over sessions lets the member's
--       other sessions decide. | Edge cases: a score of 0 (surname only) never matches.
member_level AS (
    SELECT member_id, people_id, sum(score) AS total_score, count(*) AS n_sessions
    FROM same_session
    WHERE score > 0
    GROUP BY member_id, people_id
),
-- [2b] What: the best-scoring person per member_id, with the number of people tied at that
--     score. | Why: a tie cannot be resolved automatically. | Edge cases: tied members go to the
--     fallback and, failing that, to the reviewed manual list.
best_same AS (
    SELECT *,
           count(*) OVER (PARTITION BY member_id, total_score) AS n_tied
    FROM member_level
    QUALIFY rank() OVER (PARTITION BY member_id ORDER BY total_score DESC) = 1
),

-- [3] What: a fallback for members no same-session record matches, against every LegiScan
--     person, any session, any chamber, with a stricter score (at least one shared given
--     name). | Why: LIS 2023 lists Lamont Bagby in the House; LegiScan 2023 already has him in
--     the Senate. | Edge cases: ties are not resolved here; they go to the review list.
any_person AS (
    SELECT DISTINCT people_id, last_name_norm, given_tokens FROM {{ ref('stg_legiscan_people') }}
),
-- [3b] What: fallback scores against every person of the matching surname. | Why: see [3].
--     | Edge cases: only members without a unique same-session match are tried.
fallback AS (
    SELECT l.member_id, p.people_id,
           max(len(list_intersect(string_split(trim(l.full_name_norm), ' '), p.given_tokens)))
                                                                   AS score
    FROM {{ ref('stg_lis_members') }} AS l
    JOIN any_person AS p ON ends_with(l.full_name_norm, ' ' || p.last_name_norm)
    WHERE l.member_id NOT IN (SELECT member_id FROM best_same WHERE n_tied = 1)
    GROUP BY l.member_id, p.people_id
    HAVING max(len(list_intersect(string_split(trim(l.full_name_norm), ' '), p.given_tokens))) >= 1
),
-- [3c] What: the best fallback per member, with ties counted. | Why: as best_same.
--     | Edge cases: a tie here is left unmatched for review.
best_fallback AS (
    SELECT *, count(*) OVER (PARTITION BY member_id, score) AS n_tied
    FROM fallback
    QUALIFY rank() OVER (PARTITION BY member_id ORDER BY score DESC) = 1
),

-- [4] What: every LIS member with its latest name and chamber. | Why: the output lists each
--     member once. | Edge cases: a member who changed chamber keeps one id per chamber.
members AS (
    SELECT member_id,
           arg_max(member_name, session_code)                      AS member_name,
           arg_max(chamber, session_code)                          AS chamber,
           min(session_code)                                       AS first_session_code,
           max(session_code)                                       AS last_session_code
    FROM {{ ref('stg_lis_members') }}
    GROUP BY member_id
)

-- [5] What: the chosen person, with how it was chosen; the reviewed seed wins.
--     | Why: every match is explainable, and unresolved members are visible (match_method
--       'unmatched'), as D-25 requires. | Edge cases: a seed row with no people_id records a
--       member LegiScan does not have; the party then needs a member_party_overrides row.
SELECT
    m.member_id,
    m.member_name,
    m.chamber,
    m.first_session_code,
    m.last_session_code,
    CASE
        WHEN s.member_id IS NOT NULL THEN s.people_id
        WHEN b.n_tied = 1 THEN b.people_id
        WHEN f.n_tied = 1 THEN f.people_id
    END                                                            AS people_id,
    CASE
        WHEN s.member_id IS NOT NULL THEN 'seed'
        WHEN b.n_tied = 1 THEN 'name_same_session'
        WHEN f.n_tied = 1 THEN 'name_any_session'
        ELSE 'unmatched'
    END                                                            AS match_method,
    CASE WHEN b.n_tied = 1 THEN b.total_score WHEN f.n_tied = 1 THEN f.score END
                                                                   AS match_score,
    s.source                                                       AS seed_source
FROM members AS m
LEFT JOIN {{ ref('member_crosswalk_manual') }} AS s USING (member_id)
LEFT JOIN best_same AS b USING (member_id)
LEFT JOIN best_fallback AS f USING (member_id)
