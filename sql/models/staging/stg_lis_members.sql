-- Model:   stg_lis_members
-- Grain:   one row per (session_code, member_id) in LIS Members.csv or Sponsors.csv (2023-2027)
-- Keys:    unique (session_code, member_id)
-- Inputs:  bronze.members, bronze.sponsors
-- Leakage: none (identity only; Members.csv lists who sat in the session)
--
-- LIS names come in two forms: legacy "Adams, Dawn M." and new-era "Dawn M. Adams", with
-- suffixes ("Robert D. Orrock, Sr.") and nicknames in quotes ("Hyland F. "Buddy" Fowler, Jr.").

-- [1] What: newest file per session, trimmed fields. | Why: one version per session.
--     | Edge cases: "(deceased)" is a note, not part of the name.
WITH roster AS (
    SELECT session_code, trim(mbr_mbrno) AS member_id, trim(mbr_hou) AS chamber,
           trim(regexp_replace(mbr_name, '\s*\(deceased\)\s*', '', 'i')) AS member_name,
           'members' AS listed_in
    FROM {{ source('bronze', 'members') }}
    -- the newest version, or in an as-of build the newest fetched by the end of the day (D-66)
    QUALIFY {{ undated_version_filter('fetched_at_utc',
                                      asof_partition='session_code, trim(member_id)') }}
),

-- [1b] What: patrons in Sponsors.csv who are missing from that session's Members.csv.
--     | Why: a member who died or resigned can drop off Members.csv but still patron bills
--       (2023: Ronnie R. Campbell, H0309). | Edge cases: the chamber is the id's first letter.
sponsor_only AS (
    SELECT DISTINCT s.session_code, trim(s.member_id) AS member_id, left(trim(s.member_id), 1),
           trim(regexp_replace(s.member_name, '\s*\(deceased\)\s*', '', 'i')), 'sponsors'
    FROM {{ source('bronze', 'sponsors') }} AS s
    WHERE regexp_matches(trim(s.member_id), '^[HS][0-9]{4}$')
      AND NOT EXISTS (SELECT 1 FROM roster AS r
                      WHERE r.session_code = s.session_code AND r.member_id = trim(s.member_id))
    QUALIFY {{ undated_version_filter('s.fetched_at_utc', 's.session_code',
                                      asof_partition='s.session_code, trim(s.member_id)') }}
),
-- [2] What: roster and sponsor-only members together. | Why: one list per session.
--     | Edge cases: listed_in says which file the member came from.
newest AS (
    SELECT * FROM roster
    UNION ALL
    SELECT * FROM sponsor_only
),

-- [3] What: drop clerk notes ("Jen Kiggans - to resign 12/31") and the suffix, then put
--     "Last, Given" into "Given Last" order.
--     | Why: the suffix is the only comma in a new-era name, so it must go before the comma
--       test. | Edge cases: compound surnames ("Lopes Maldonado") stay whole in full_name.
no_suffix AS (
    SELECT *, trim(regexp_replace(regexp_replace(member_name, '\s+-\s+.*$', ''),
                                  ',?\s+(Jr\.?|Sr\.?|II|III|IV)$', '')) AS base
    FROM newest
)

-- [4] What: a normalized "given ... last" string: lower case, no punctuation, hyphens as
--     spaces, padded with a leading space so a surname can be matched with ends_with.
--     | Why: the crosswalk compares names across sources. | Edge cases: DISTINCT, as a member
--       can be in both files.
SELECT DISTINCT
    session_code,
    member_id,
    chamber,
    member_name,
    listed_in,
    ' ' || lower(trim(regexp_replace(regexp_replace(
        CASE WHEN contains(base, ',')
             THEN trim(split_part(base, ',', 2)) || ' ' || trim(split_part(base, ',', 1))
             ELSE base END,
        '["().]', ' ', 'g'), '[\s-]+', ' ', 'g')))                  AS full_name_norm
FROM no_suffix
